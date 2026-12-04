import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.logger import get_logger

logger = get_logger("autouploader.youtube")

KEYRING_SERVICE = "AutoUploader_YouTube"
KEYRING_USERNAME = "oauth_token"


class YouTubeUploadError(Exception):
    """Raised when YouTube OAuth, secure storage, or API verification fails."""


def _get_keyring():
    try:
        import keyring
        return keyring
    except ImportError as exc:
        raise YouTubeUploadError(
            "Secure token storage requires the `keyring` package. Install it via `pip install keyring`."
        ) from exc


class YouTubeClient:
    """YouTube Data API v3 OAuth + channel verification client."""

    SCOPES = [
        "https://www.googleapis.com/auth/youtube.upload",
        "https://www.googleapis.com/auth/youtube.readonly",
    ]

    def __init__(self, client_secrets_path: Path, token_path: Optional[Path] = None):
        self.client_secrets_path = Path(client_secrets_path)
        self.token_path = Path(token_path) if token_path else None

    def validate_client_secrets(self) -> Dict[str, Any]:
        if not self.client_secrets_path.is_file():
            raise YouTubeUploadError(
                f"OAuth credentials file not found at {self.client_secrets_path}. "
                "Download Desktop App OAuth JSON from Google Cloud Console."
            )
        try:
            data = json.loads(self.client_secrets_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise YouTubeUploadError(f"Invalid client_secrets.json: {exc}") from exc

        cfg = data.get("installed") or data.get("web")
        if not isinstance(cfg, dict) or not cfg.get("client_id") or not cfg.get("client_secret"):
            raise YouTubeUploadError(
                "Invalid OAuth client_secrets.json structure: missing 'installed.client_id' or 'client_secret'."
            )
        return data

    @staticmethod
    def import_client_secrets(source_path: Path, dest_path: Path) -> str:
        """Validate and copy a user's client_secrets.json into app-managed storage."""
        src = Path(source_path)
        if not src.is_file() or src.stat().st_size == 0:
            raise YouTubeUploadError("Selected OAuth credentials file is missing or empty.")
        YouTubeClient(src).validate_client_secrets()
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        return src.name

    @staticmethod
    def remove_client_secrets(dest_path: Path) -> bool:
        """Remove the app-managed client_secrets.json copy."""
        dest = Path(dest_path)
        if dest.is_file():
            dest.unlink()
            return True
        return False

    def _save_token_json(self, token_json: str) -> None:
        kr = _get_keyring()
        try:
            kr.set_password(KEYRING_SERVICE, KEYRING_USERNAME, token_json)
        except Exception as exc:
            raise YouTubeUploadError(f"Failed to store OAuth token in Windows Credential Manager: {exc}") from exc

    def _load_token_json(self) -> Optional[str]:
        kr = _get_keyring()
        try:
            return kr.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
        except Exception as exc:
            raise YouTubeUploadError(f"Failed to read OAuth token from Windows Credential Manager: {exc}") from exc

    def _delete_token(self) -> bool:
        kr = _get_keyring()
        try:
            existing = kr.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
            if existing is not None:
                kr.delete_password(KEYRING_SERVICE, KEYRING_USERNAME)
                return True
            return False
        except Exception as exc:
            raise YouTubeUploadError(f"Failed to remove OAuth token from Windows Credential Manager: {exc}") from exc

    def is_authenticated(self) -> bool:
        try:
            return self._load_token_json() is not None
        except YouTubeUploadError:
            return False

    def disconnect(self) -> bool:
        """Remove stored OAuth token from secure storage."""
        return self._delete_token()

    def _load_credentials(self):
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing Google Auth packages. Install `google-auth` and `google-auth-oauthlib`."
            ) from exc

        raw = self._load_token_json()
        if not raw:
            raise YouTubeUploadError("YouTube account is not connected.")

        try:
            info = json.loads(raw)
            creds = Credentials.from_authorized_user_info(info, self.SCOPES)
        except Exception as exc:
            raise YouTubeUploadError(f"Stored OAuth token is invalid: {exc}") from exc

        if not creds.valid:
            if creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                    self._save_token_json(creds.to_json())
                except Exception as exc:
                    raise YouTubeUploadError(
                        f"OAuth token refresh failed (token may be revoked or expired): {exc}"
                    ) from exc
            else:
                raise YouTubeUploadError("OAuth credentials are invalid or revoked. Please reconnect.")
        return creds

    def authenticate(self) -> Dict[str, Any]:
        """Run OAuth 2.0 Desktop App flow, store token securely, and return channel info."""
        self.validate_client_secrets()
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing `google-auth-oauthlib`. Install it via `pip install -r requirements.txt`."
            ) from exc

        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secrets_path), self.SCOPES)
            creds = flow.run_local_server(port=0)
        except Exception as exc:
            raise YouTubeUploadError(f"OAuth authorization failed or was cancelled: {exc}") from exc

        self._save_token_json(creds.to_json())
        return self.get_channel_info()

    def get_channel_info(self) -> Dict[str, Any]:
        """Retrieve authenticated YouTube channel details via channels.list(mine=True)."""
        try:
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing `google-api-python-client`. Install it via `pip install -r requirements.txt`."
            ) from exc

        creds = self._load_credentials()
        try:
            youtube = build("youtube", "v3", credentials=creds)
            resp = youtube.channels().list(part="snippet", mine=True).execute()
        except Exception as exc:
            raise YouTubeUploadError(f"YouTube API channels.list failed: {exc}") from exc

        items = resp.get("items") or []
        if not items:
            raise YouTubeUploadError("No YouTube channel found for the authenticated Google account.")
        ch = items[0]
        snippet = ch.get("snippet") or {}
        thumbs = snippet.get("thumbnails") or {}
        thumb_url = (thumbs.get("default") or {}).get("url")
        return {
            "channel_id": ch.get("id"),
            "channel_name": snippet.get("title"),
            "channel_title": snippet.get("title"),
            "description": snippet.get("description", ""),
            "custom_url": snippet.get("customUrl"),
            "thumbnail_url": thumb_url,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

    def upload_video(
        self,
        video_path: Path,
        title: str,
        description: str,
        hashtags: str = "",
        tags: Optional[List[str]] = None,
        visibility: str = "public",
        category_id: str = "22",
        made_for_kids: bool = False,
        notify_subscribers: bool = True,
        publish_at: Optional[str] = None,
        progress_cb=None,
    ) -> Dict[str, Any]:
        """Upload video to YouTube and verify returned video ID and status."""
        path = Path(video_path)
        if not path.is_file():
            raise YouTubeUploadError(f"Video file not found: {path}")

        if publish_at:
            try:
                dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
                if dt <= datetime.now(timezone.utc):
                    raise YouTubeUploadError("Scheduled publish time must be in the future.")
            except ValueError as exc:
                raise YouTubeUploadError(f"Invalid scheduled publish time: {publish_at}") from exc

        try:
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            raise YouTubeUploadError(
                "Missing YouTube API packages. Install `google-api-python-client` and `google-auth-oauthlib`."
            ) from exc

        creds = self._load_credentials()
        youtube = build("youtube", "v3", credentials=creds)

        full_desc = f"{description.strip()}\n\n{hashtags.strip()}".strip()
        status_body: Dict[str, Any] = {
            "privacyStatus": "private" if publish_at else visibility,
            "selfDeclaredMadeForKids": bool(made_for_kids),
        }
        if publish_at:
            status_body["publishAt"] = publish_at

        body = {
            "snippet": {
                "title": title.strip() or path.stem,
                "description": full_desc,
                "categoryId": category_id,
                "tags": [t.strip() for t in (tags or []) if t.strip()],
            },
            "status": status_body,
        }

        media = MediaFileUpload(str(path), chunksize=4 * 1024 * 1024, resumable=True)
        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
            notifySubscribers=bool(notify_subscribers),
        )

        response = None
        retries = 0
        while response is None:
            try:
                status, response = request.next_chunk()
                retries = 0
                if status and progress_cb:
                    progress_cb(int(status.progress() * 100))
            except Exception as exc:
                retries += 1
                if retries > 3:
                    raise YouTubeUploadError(f"Upload failed after retries: {exc}") from exc
                time.sleep(min(2 ** retries, 8))

        video_id = (response or {}).get("id")
        if not video_id:
            raise YouTubeUploadError("YouTube API did not return a video ID.")

        ret_status = (response or {}).get("status") or {}
        if publish_at and not ret_status.get("publishAt"):
            raise YouTubeUploadError("YouTube did not confirm the scheduled publishAt timestamp.")

        return {
            "video_id": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "privacy_status": ret_status.get("privacyStatus"),
            "publish_at": ret_status.get("publishAt"),
            "verified": True,
        }
