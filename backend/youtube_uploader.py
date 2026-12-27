import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional


try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    _GOOGLE_AVAILABLE = True
except ImportError:
    _GOOGLE_AVAILABLE = False


CHUNK_SIZE = 8 * 1024 * 1024  # resumable chunk; must be a multiple of 256 KiB
UPLOAD_LOG_KEEP_DAYS = 60
UPLOAD_LOG_MAX_FILES = 500


class CredentialsUnavailable(RuntimeError):
    """No usable OAuth token and prompting is not allowed (raised before any upload request)."""


class PastPublishTime(ValueError):
    """publishAt is not in the future; raised before any network request."""


def non_interactive() -> bool:
    """True under Task Scheduler/CI: never open a browser or wait for consent."""
    return os.environ.get("YT_NON_INTERACTIVE", "").strip().lower() in ("1", "true", "yes", "on")


def _alert(event: str, message: str) -> None:
    try:
        from core.notify import notify
        notify(event, message, level="error")
    except Exception:
        pass


def _write_credentials_file(token_path: Path, creds) -> None:
    """Serialize credentials with ``to_json()`` and persist them atomically.

    ``Credentials.to_json_file`` was removed from google-auth; calling it fails
    with AttributeError. This mirrors the Sideplot scheduler's secure persistence
    without importing that module (no awkward uploader -> scheduler coupling).

    The JSON is written to a same-directory ``mkstemp`` file, flushed/fsynced,
    then promoted with ``os.replace`` so a reader sees a complete token only.
    On failure the temp file is removed. ``chmod 0o600`` is best-effort and
    POSIX-only: Windows cannot set a DACL via chmod, and ``os.replace`` inherits
    the parent directory's ACL, so token privacy on Windows relies on the
    containing directory (e.g. ``~``) being private to the user. A custom DACL
    on an old token is not copied; doing so needs pywin32, which is not an
    installed dependency. Token contents are never printed or logged.
    """
    payload = creds.to_json()
    token_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(token_path.parent), prefix=token_path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass  # best-effort; POSIX mode bits unavailable on some filesystems
        os.replace(tmp_name, token_path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def get_youtube_credentials(token_path: Optional[str] = None) -> Optional[Credentials]:
    """
    Get or create YouTube API credentials using OAuth2.
    
    This function will:
    1. Check for existing token.json
    2. If not found, open browser for OAuth2 consent
    3. Save the credentials for future use
    
    Args:
        token_path: Path to token.json (defaults to ~/.youtube_token.json)
    
    Returns:
        Credentials object or None if authentication fails
    """
    if not _GOOGLE_AVAILABLE:
        print("Warning: Google libraries not available. Skipping YouTube authentication.")
        return None
    
    if token_path is None:
        token_path = str(Path.home() / ".youtube_token.json")
    
    token_path = Path(token_path)
    
    # Check if we already have valid credentials
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), ['https://www.googleapis.com/auth/youtube.upload'])
            if non_interactive() and not creds.valid and creds.expired and creds.refresh_token:
                # Refresh up front: a revoked/expired (Testing-mode, 7-day) refresh token would
                # otherwise surface mid-request, where the outcome is misread as uncertain.
                creds.refresh(Request())
                _write_credentials_file(token_path, creds)
            if creds.valid or creds.expired and creds.refresh_token:
                return creds
        except Exception as e:
            print(f"Warning: Existing credentials invalid: {e}")
            if non_interactive():
                _alert("oauth_failure", f"YouTube token refresh failed ({type(e).__name__}); re-authorize interactively")
                raise CredentialsUnavailable(f"token refresh failed: {type(e).__name__}") from e
            # Continue with re-authentication

    if non_interactive():
        _alert("oauth_failure", f"No usable YouTube token at {token_path}; run the uploader once interactively")
        raise CredentialsUnavailable(f"no usable token at {token_path} and YT_NON_INTERACTIVE is set")
    
    # Check if client_secrets.json exists
    client_secrets_path = Path(__file__).parent / "client_secrets.json"
    if not client_secrets_path.exists():
        print(f"Error: client_secrets.json not found at {client_secrets_path}")
        return None
    
    try:
        # OAuth2 flow
        flow = InstalledAppFlow.from_client_secrets_file(
            str(client_secrets_path),
            ['https://www.googleapis.com/auth/youtube.upload']
            + [x.strip() for x in os.environ.get('YT_OAUTH_EXTRA_SCOPES', '').split(',') if x.strip()]
        )
        
        print(f"\n[YouTube] Authentication Required")
        print(f"   Opening browser at localhost for OAuth2 consent...")
        print(f"   Token will be saved to: {token_path}")
        print(f"   Please complete the authentication in your browser.")
        
        # Use local server for OAuth2 flow
        creds = flow.run_local_server(
            port=8080,
            authorization_prompt_message="Please visit this URL to authorize the application: {url}",
            success_message="Authentication successful! You can close this browser window."
        )
        
        # Save credentials (to_json_file was removed from google-auth)
        _write_credentials_file(token_path, creds)

        print(f"   [OK] Credentials saved to {token_path}")
        return creds
        
    except Exception as e:
        print(f"Error during YouTube authentication: {e}")
        return None


class UploadOutcomeUncertain(Exception):
    def __init__(self, message, video_id=None):
        super().__init__(message)
        self.video_id = video_id


def _parse_publish_instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError('publish time must include a timezone')
    return value.astimezone(timezone.utc)


def _utc_publish_at(value):
    return _parse_publish_instant(value).isoformat().replace('+00:00', 'Z')


def _scheduled_publish_at(short):
    value = short.get('scheduled_upload_time') or short.get('publish_at') or short.get('publishAt')
    if not value:
        return None
    instant = _parse_publish_instant(value)
    if instant.microsecond:
        raise ValueError('publish time must use whole seconds')
    if instant <= datetime.now(timezone.utc):
        raise PastPublishTime('publish time must be in the future')
    return _utc_publish_at(instant)


def _verify_scheduled_response(response, expected):
    video_id = response.get('id') if isinstance(response, dict) else None
    status = response.get('status') if isinstance(response, dict) else None
    try:
        valid = (isinstance(status, dict) and status.get('privacyStatus') == 'private'
                 and _parse_publish_instant(status.get('publishAt')) == _parse_publish_instant(expected) and video_id)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise UploadOutcomeUncertain('Upload outcome uncertain; reconcile with YouTube before retrying', video_id)


def upload_to_youtube(short: dict, creds: Optional[Credentials] = None, *, receipt_callback=None) -> bool:
    """
    Upload a video to YouTube using the Google YouTube Data API v3.
    
    To use this function, you need to:
    1. Set up OAuth2 credentials in Google Cloud Console (installed app type)
    2. Create client_secrets.json in the backend/ directory
    3. Run this function with valid credentials
    
    Args:
        short: Dictionary containing video data with keys:
            - id: Video ID
            - titles: List of video titles
            - description: Video description
            - script: Video script/text
            - tags: Video tags
            - video_path: Path to video file
            - duration: Video duration in seconds
            - hook: Hook text
        creds: Optional Credentials object (will auto-load from token.json if None)
    
    Returns:
        True if upload was successful, False otherwise
    """
    publish_at = _scheduled_publish_at(short)
    if not _GOOGLE_AVAILABLE:
        print(f"[ERROR] Google API client not available. Install 'google-api-python-client' and 'google-auth-oauthlib'")
        return False
    
    # Get credentials if not provided
    if creds is None:
        creds = get_youtube_credentials()
        if creds is None:
            return False
    
    try:
        # Build YouTube service
        youtube = build('youtube', 'v3', credentials=creds)
        
        # Prepare video metadata
        body = {
            'snippet': {
                'title': short.get('titles', [''])[0],
                'description': short.get('description', ''),
                'tags': short.get('tags', []),
                'categoryId': str(short.get('categoryId', short.get('category_id', '24'))),
                'defaultLanguage': 'en',
            },
            'status': {
                'privacyStatus': 'private' if publish_at else short.get('privacyStatus', short.get('privacy', 'unlisted')),
                'selfDeclaredMadeForKids': False
            }
        }
        if publish_at:
            body['status']['publishAt'] = publish_at
        
        # Prepare media file
        video_path = short['video_path']
        if not Path(video_path).exists():
            print(f"[ERROR] Video file not found: {video_path}")
            return False
        
        media = MediaFileUpload(
            video_path,
            chunksize=CHUNK_SIZE,
            resumable=True,
            mimetype='video/mp4'
        )
        
        # Upload video
        print(f"[UPLOADING] Starting upload of {short['id']}...")
        print(f"              File: {Path(video_path).name}")
        print(f"              Title: {body['snippet']['title'][:60]}...")
        print(f"              Privacy: {body['status']['privacyStatus']}")
        
        request = youtube.videos().insert(
            part='snippet,status',
            body=body,
            media_body=media
        )
        
        # Execute upload with progress tracking
        response = None
        while response is None:
            try:
                status, response = request.next_chunk(num_retries=3)  # retries 5xx/transport inside one chunk
            except TypeError as exc:
                if 'num_retries' not in str(exc):
                    raise
                status, response = request.next_chunk()
            heartbeat = short.get('_heartbeat')
            if heartbeat is not None:
                try:
                    heartbeat()  # keep the 10-minute queue lease alive on long uploads
                except Exception:
                    pass
            if status:
                progress = int(status.progress() * 100)
                print(f"      Upload progress: {progress}% ({status.total_size} bytes)")
        
        video_id = response.get('id') if isinstance(response, dict) else None
        if video_id and receipt_callback is not None:
            receipt_callback(video_id)
        if publish_at:
            _verify_scheduled_response(response, publish_at)
        video_id = response['id']
        print(f"[SUCCESS] Upload complete! Video ID: {video_id}")
        
        # Set thumbnail if available
        if 'thumbnail_path' in short and not short.get('thumbnail_deferred'):
            thumbnail_path = short['thumbnail_path']
            if Path(thumbnail_path).exists():
                try:
                    youtube.thumbnails().set(
                        videoId=video_id,
                        media_body=MediaFileUpload(thumbnail_path, mimetype='image/jpeg')
                    ).execute()
                    print(f"      Thumbnail set successfully")
                except Exception as e:
                    print(f"      Warning: Failed to set thumbnail: {e}")
        
        # Log the upload
        log_dir = Path(__file__).parent / "upload_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_entry = {
            'short_id': short['id'],
            'youtube_video_id': video_id,
            'title': body['snippet']['title'],
            'description': body['snippet']['description'],
            'video_path': short['video_path'],
            'upload_time': datetime.now().isoformat(),
            'status': 'success',
            'privacy': body['status']['privacyStatus'],
            'thumbnail_path': short.get('thumbnail_path'),
            'error': None
        }
        
        log_file = log_dir / f"upload_{short['id']}_{video_id}.json"
        with open(log_file, 'w') as f:
            json.dump(log_entry, f, indent=2)
        rotate_upload_logs(log_dir)
        
        print(f"              Log saved: {log_file}")
        
        return True
        
    except UploadOutcomeUncertain:
        raise
    except HttpError as e:
        if receipt_callback is not None:
            raise
        error_message = f"[ERROR] YouTube API error: {e}"
        print(error_message)
        
        # Log the error
        log_dir = Path(__file__).parent / "upload_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_entry = {
            'short_id': short.get('id', 'unknown'),
            'youtube_video_id': None,
            'title': short.get('titles', [''])[0],
            'video_path': short.get('video_path'),
            'upload_time': datetime.now().isoformat(),
            'status': 'failed',
            'error': str(e)
        }
        
        log_file = log_dir / f"upload_{short.get('id', 'unknown')}_error.json"
        with open(log_file, 'w') as f:
            json.dump(log_entry, f, indent=2)
        
        return False
        
    except Exception as e:
        error_message = f"[ERROR] Upload failed: {e}"
        print(error_message)
        
        # Log the error
        log_dir = Path(__file__).parent / "upload_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_entry = {
            'short_id': short.get('id', 'unknown'),
            'youtube_video_id': None,
            'title': short.get('titles', [''])[0],
            'video_path': short.get('video_path'),
            'upload_time': datetime.now().isoformat(),
            'status': 'failed',
            'error': str(e)
        }
        
        log_file = log_dir / f"upload_{short.get('id', 'unknown')}_error.json"
        with open(log_file, 'w') as f:
            json.dump(log_entry, f, indent=2)
        
        return False


def rotate_upload_logs(log_dir: Path, keep_days: int = UPLOAD_LOG_KEEP_DAYS, max_files: int = UPLOAD_LOG_MAX_FILES) -> int:
    """Delete upload_*.json logs older than ``keep_days`` or beyond the newest ``max_files``."""
    import time
    removed = 0
    try:
        files = sorted((f for f in Path(log_dir).glob('upload_*.json') if f.is_file()),
                       key=lambda f: f.stat().st_mtime, reverse=True)
        cutoff = time.time() - keep_days * 86400
        for index, f in enumerate(files):
            if index >= max_files or f.stat().st_mtime < cutoff:
                f.unlink()
                removed += 1
    except OSError:
        pass
    return removed


def build_service(creds=None):
    if not _GOOGLE_AVAILABLE:
        raise CredentialsUnavailable('Google API client libraries are not installed')
    creds = creds or get_youtube_credentials()
    if creds is None:
        raise CredentialsUnavailable('no YouTube credentials')
    return build('youtube', 'v3', credentials=creds, cache_discovery=False)


def preflight_credentials(youtube=None) -> dict:
    """Cheap auth check before any upload work: refresh the token, then channels.list (1 quota unit).

    A token granted only the upload scope cannot call channels.list (403); that is
    reported as ``scope_limited`` and is not a failure. Never opens a browser when
    YT_NON_INTERACTIVE is set.
    """
    try:
        youtube = youtube or build_service()
    except CredentialsUnavailable as exc:
        return {'ok': False, 'detail': str(exc), 'scope_limited': False}
    try:
        youtube.channels().list(part='id', mine=True).execute()
        return {'ok': True, 'detail': 'channels.list ok', 'scope_limited': False}
    except Exception as exc:
        status = getattr(getattr(exc, 'resp', None), 'status', None)
        if status == 403 and 'insufficient' in str(exc).lower():
            return {'ok': True, 'detail': 'token has upload scope only; channels.list skipped', 'scope_limited': True}
        _alert('oauth_failure', f'YouTube preflight failed: {type(exc).__name__}')
        return {'ok': False, 'detail': f'{type(exc).__name__}: {exc}'[:300], 'scope_limited': False}


def set_thumbnail(video_id: str, thumbnail_path, creds=None, youtube=None, expected_sha256: str | None = None) -> None:
    """thumbnails.set (50 quota units) as its own step so it can retry without re-uploading."""
    path = Path(thumbnail_path)
    if not path.is_file():
        raise FileNotFoundError(f'thumbnail missing: {path}')
    if expected_sha256:
        import hashlib
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha256:
            raise ValueError('thumbnail changed since it was queued')
    youtube = youtube or build_service(creds)
    youtube.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(path), mimetype='image/jpeg')).execute()


def fetch_recent_uploads(youtube, max_items: int = 50) -> list[dict]:
    """Recent uploads of the authorized channel: channels.list -> uploads playlist -> videos.list (3 units).

    Needs a token with the youtube.readonly scope (the upload-only scope cannot read).
    """
    channel = youtube.channels().list(part='contentDetails', mine=True).execute()
    playlist = channel['items'][0]['contentDetails']['relatedPlaylists']['uploads']
    items = youtube.playlistItems().list(part='contentDetails', playlistId=playlist, maxResults=min(max_items, 50)).execute().get('items', [])
    ids = [item['contentDetails']['videoId'] for item in items]
    if not ids:
        return []
    videos = youtube.videos().list(part='snippet,status', id=','.join(ids)).execute().get('items', [])
    return [{'id': v['id'], 'title': v.get('snippet', {}).get('title', ''),
             'privacy': v.get('status', {}).get('privacyStatus'), 'publish_at': v.get('status', {}).get('publishAt')}
            for v in videos]


"""
REAL YOUTUBE UPLOAD IMPLEMENTATION TEMPLATE:

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from backend.youtube_uploader import _scheduled_publish_at, _verify_scheduled_response, UploadOutcomeUncertain

def upload_to_youtube_real(short: dict) -> bool:
    publish_at = _scheduled_publish_at(short)
    try:
        # Load OAuth2 credentials
        creds = Credentials.from_authorized_user_file('token.json', ['https://www.googleapis.com/auth/youtube.upload'])
        
        youtube = build('youtube', 'v3', credentials=creds)
        
        # Prepare request body
        request_body = {
            'snippet': {
                'title': short.get('titles', ['Untitled'])[0],
                'description': short.get('description', short.get('script', '')),
                'tags': short.get('tags', []),
                'categoryId': str(short.get('categoryId', short.get('category_id', '24')))
            },
            'status': {
                'privacyStatus': short.get('privacyStatus', short.get('privacy', 'unlisted')),
                'selfDeclaredMadeForKids': False
            }
        }
        if publish_at:
            request_body['status']['privacyStatus'] = 'private'
            request_body['status']['publishAt'] = publish_at
        
        # Upload video
        media = MediaFileUpload(
            short['video_path'],
            chunksize=-1,
            resumable=True,
            mimetype='video/mp4'
        )
        
        request = youtube.videos().insert(
            part='snippet,status',
            body=request_body,
            media_body=media
        )
        
        response = request.execute()
        if publish_at:
            _verify_scheduled_response(response, publish_at)
        
        print(f"Uploaded video ID: {response['id']}")
        return True
        
    except UploadOutcomeUncertain:
        raise
    except Exception as e:
        print(f"Upload failed: {e}")
        return False
"""
