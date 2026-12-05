"""Render a disposable synthetic video and verify its video stream."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path


def render(directory):
    output = Path(directory) / 'smoke_probe.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=size=1080x1920:rate=5', '-t', '1', '-c:v', 'mpeg4', str(output)], check=True)
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(output)], check=True, capture_output=True, text=True)
    if not output.stat().st_size or not any(s['codec_type'] == 'video' for s in json.loads(probe.stdout)['streams']):
        raise RuntimeError('Smoke render contains no video')
    print(f'Video smoke passed: {output}')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        render(directory)
