import json
from pathlib import Path
from datetime import datetime
from typing import Optional


try:
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from googleapiclient.errors import HttpError
    _GOOGLE_AVAILABLE = True
except ImportError:
    _GOOGLE_AVAILABLE = False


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
            if creds.valid or creds.expired and creds.refresh_token:
                return creds
        except Exception as e:
            print(f"Warning: Existing credentials invalid: {e}")
            # Continue with re-authentication
    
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
        )
        
        print(f"\n🔑 YouTube Authentication Required")
        print(f"   Opening browser at localhost for OAuth2 consent...")
        print(f"   Token will be saved to: {token_path}")
        print(f"   Please complete the authentication in your browser.")
        
        # Use local server for OAuth2 flow
        creds = flow.run_local_server(
            port=8080,
            authorization_prompt_message="Please visit this URL to authorize the application: {url}",
            success_message="Authentication successful! You can close this browser window."
        )
        
        # Save credentials
        token_path.parent.mkdir(parents=True, exist_ok=True)
        creds.to_json_file(str(token_path))
        
        print(f"   ✓ Credentials saved to {token_path}")
        return creds
        
    except Exception as e:
        print(f"Error during YouTube authentication: {e}")
        return None


def upload_to_youtube(short: dict, creds: Optional[Credentials] = None) -> bool:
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
                'categoryId': '20',  # Entertainment
                'defaultLanguage': 'en',
            },
            'status': {
                'privacyStatus': 'unlisted',
                'selfDeclaredMadeForKids': False
            }
        }
        
        # Prepare media file
        video_path = short['video_path']
        if not Path(video_path).exists():
            print(f"[ERROR] Video file not found: {video_path}")
            return False
        
        media = MediaFileUpload(
            video_path,
            chunksize=-1,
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
            status, response = request.next_chunk()
            if status:
                progress = int(status.progress() * 100)
                print(f"      Upload progress: {progress}% ({status.total_size} bytes)")
        
        video_id = response['id']
        print(f"[SUCCESS] Upload complete! Video ID: {video_id}")
        
        # Set thumbnail if available
        if 'thumbnail_path' in short:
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
        
        print(f"              Log saved: {log_file}")
        
        return True
        
    except HttpError as e:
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


"""
REAL YOUTUBE UPLOAD IMPLEMENTATION TEMPLATE:

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def upload_to_youtube_real(short: dict) -> bool:
    try:
        # Load OAuth2 credentials
        creds = Credentials.from_authorized_user_file('token.json', ['https://www.googleapis.com/auth/youtube.upload'])
        
        youtube = build('youtube', 'v3', credentials=creds)
        
        # Prepare request body
        request_body = {
            'snippet': {
                'title': short.get('titles', ['Untitled'])[0],
                'description': short.get('script', ''),
                'tags': ['horror', 'mystery', 'short'],
                'categoryId': '24'  # Entertainment
            },
            'status': {
                'privacyStatus': 'public',
                'selfDeclaredMadeForKids': False
            }
        }
        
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
        
        print(f"Uploaded video ID: {response['id']}")
        return True
        
    except Exception as e:
        print(f"Upload failed: {e}")
        return False
"""
