from flask import Flask, jsonify, request
from flask_cors import CORS
from flask_talisman import Talisman
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from dotenv import load_dotenv
import threading
import time
from pathlib import Path
import sys
import os

# Load environment variables
load_dotenv()

# Add project root to sys.path to allow imports from backend package
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.queue_manager import QueueManager
from backend.scheduler import Scheduler


app = Flask(__name__)

# Security: Set secret key
app.secret_key = os.getenv('FLASK_SECRET_KEY', 'dev_key_do_not_use_in_prod')

# Security: Strict CORS
CORS(app, resources={r"/api/*": {"origins": os.getenv('CORS_ORIGINS', 'http://localhost:5000').split(',')}})

# Security: HTTP Headers (HSTS, Content Security Policy, etc.)
# Force HTTPS is disabled for local dev (content_security_policy=None for API mode flexibility)
Talisman(app, force_https=False, content_security_policy=None)

# Security: Rate Limiting
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[os.getenv('RATE_LIMIT', "200 per minute")],
    storage_uri="memory://"
)

queue_manager = QueueManager()
scheduler = Scheduler(queue_manager)


@app.route('/', methods=['GET'])
def index():
    return jsonify({
        'status': 'online',
        'service': 'PlotFlicks Backend API',
        'endpoints': [
            '/api/shorts',
            '/api/stats',
            '/api/schedule'
        ]
    })


@app.route('/api/shorts', methods=['GET'])
def list_shorts():
    status_filter = request.args.get('status')
    shorts = queue_manager.get_all_shorts(status_filter)
    return jsonify(shorts)


@app.route('/api/stats', methods=['GET'])
def get_stats():
    return jsonify(queue_manager.get_stats())


@app.route('/api/shorts/<short_id>', methods=['GET'])
def get_short(short_id):
    short = queue_manager.get_short(short_id)
    if not short:
        return jsonify({'error': 'Short not found'}), 404
    return jsonify(short)


@app.route('/api/video/<short_id>', methods=['GET'])
def serve_video(short_id):
    short = queue_manager.get_short(short_id)
    if not short:
        return jsonify({'error': 'Short not found'}), 404
    
    video_path = Path(short['video_path'])
    if not video_path.exists():
        return jsonify({'error': 'Video file not found'}), 404
        
    from flask import send_file
    return send_file(video_path, mimetype='video/mp4')


@app.route('/api/shorts/<short_id>/approve', methods=['POST'])
def approve_short(short_id):
    short = queue_manager.get_short(short_id)
    if not short:
        return jsonify({'error': 'Short not found'}), 404
    
    if short['status'] != 'pending_approval':
        return jsonify({'error': 'Short cannot be approved'}), 400
    
    scheduled_time = scheduler.schedule_next_slot(short)
    queue_manager.update_short_status(short_id, 'approved', scheduled_upload_time=scheduled_time)
    
    return jsonify({'status': 'approved', 'scheduled_upload_time': scheduled_time})


@app.route('/api/shorts/<short_id>/reject', methods=['POST'])
def reject_short(short_id):
    short = queue_manager.get_short(short_id)
    if not short:
        return jsonify({'error': 'Short not found'}), 404
    
    queue_manager.update_short_status(short_id, 'rejected')
    return jsonify({'status': 'rejected'})


@app.route('/api/schedule', methods=['GET'])
def get_schedule():
    schedule = queue_manager.get_scheduled_shorts()
    upload_status = scheduler.get_upload_status()
    return jsonify({
        'scheduled_shorts': schedule,
        'upload_paused': upload_status['paused']
    })


@app.route('/api/schedule/pause', methods=['POST'])
def pause_uploads():
    scheduler.pause_uploads()
    return jsonify({'status': 'paused'})


@app.route('/api/schedule/resume', methods=['POST'])
def resume_uploads():
    scheduler.resume_uploads()
    return jsonify({'status': 'resumed'})


def background_upload_worker():
    while True:
        if not scheduler.is_paused():
            scheduler.process_pending_uploads()
        time.sleep(60)


if __name__ == '__main__':
    upload_thread = threading.Thread(target=background_upload_worker, daemon=True)
    upload_thread.start()
    
    app.run(host='0.0.0.0', port=5000, debug=True)
