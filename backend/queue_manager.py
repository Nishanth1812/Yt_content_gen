import json
import os
import threading
from pathlib import Path
from datetime import datetime
from typing import Optional, List


class QueueManager:
    def __init__(self, state_file: str = None):
        if state_file is None:
            state_file = str(Path(__file__).parent / "queue_state.json")
        self.state_file = Path(state_file)
        self._lock = threading.Lock()
        self.state = self._load_state()
    
    def _load_state(self) -> dict:
        if self.state_file.exists():
            with open(self.state_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        return {"shorts": []}
    
    def _save_state(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump(self.state, f, indent=2)
    
    def _reload(self):
        """Re-read the state file to see external process changes."""
        try:
            with self._lock:
                self.state = self._load_state()
        except Exception:
            pass

    def add_short(self, short_data: dict) -> str:
        with self._lock:
            self.state = self._load_state()
            short_data['status'] = 'pending_approval'
            short_data['created_at'] = datetime.now().isoformat()
            self.state['shorts'].append(short_data)
            self._save_state()
        return short_data['id']
    
    def get_short(self, short_id: str) -> Optional[dict]:
        self._reload()
        for short in self.state['shorts']:
            if short['id'] == short_id:
                return short
        return None
    
    def get_all_shorts(self, status_filter: Optional[str] = None) -> List[dict]:
        self._reload()
        if status_filter:
            return [s for s in self.state['shorts'] if s['status'] == status_filter]
        return self.state['shorts']
    
    def get_scheduled_shorts(self) -> List[dict]:
        self._reload()
        scheduled = [s for s in self.state['shorts'] if s['status'] in ['approved', 'scheduled']]
        return sorted(scheduled, key=lambda x: x.get('scheduled_upload_time', ''))
    
    def update_short_status(self, short_id: str, status: str, **kwargs):
        with self._lock:
            self.state = self._load_state()
            for short in self.state['shorts']:
                if short['id'] == short_id:
                    short['status'] = status
                    for key, value in kwargs.items():
                        short[key] = value
                    self._save_state()
                    return True
        return False
    
    def get_stats(self) -> dict:
        self._reload()
        total = len(self.state['shorts'])
        by_status = {}
        for short in self.state['shorts']:
            status = short['status']
            by_status[status] = by_status.get(status, 0) + 1
        
        return {
            'total_shorts': total,
            'by_status': by_status
        }
