"""Small offline contracts at ClipNova's local media boundaries."""
import json
import socket
import subprocess

import pytest

from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.providers.local import LocalClipProvider
from pipeline.clipnova.providers.authorized import AuthorizedProviderPlaceholder, ProviderConfigurationError
from pipeline.clipnova.render import _mux_video_audio


@pytest.mark.ffmpeg
def test_local_artifact_mux_is_probeable(tmp_path):
    source = tmp_path / 'source.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                    'testsrc=size=160x240:rate=5', '-t', '1', '-c:v', 'mpeg4', str(source)], check=True)
    clip = ClipSource(clip_id='local', local_path=source, game='Game', title='Test')
    staged, = LocalClipProvider([clip], allowed_roots=[tmp_path]).iter_sources()
    output = tmp_path / 'muxed.mp4'
    assert _mux_video_audio(staged.local_path, None, output)
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(output)],
                           capture_output=True, text=True, check=True)
    assert output.stat().st_size > 0
    assert any(stream['codec_type'] == 'video' for stream in json.loads(probe.stdout)['streams'])


@pytest.mark.contract
def test_provider_boundary_stays_offline_and_fails_closed(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError('network access at offline provider boundary')
    monkeypatch.setattr(socket, 'create_connection', no_network)
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    local = tmp_path / 'licensed.mp4'
    local.write_bytes(b'fixture')
    valid = ClipSource(clip_id='valid', local_path=local, game='Game', title='Test')
    missing = ClipSource(clip_id='missing', local_path=tmp_path / 'missing.mp4', game='Game', title='Test')
    provider = LocalClipProvider([missing, valid], allowed_roots=[tmp_path])
    assert tuple(provider.iter_sources()) == (valid,)
    assert 'does not exist' in provider.issues[0].message
    with pytest.raises(ProviderConfigurationError, match='not configured'):
        tuple(AuthorizedProviderPlaceholder().iter_sources())
