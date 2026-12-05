import json
import socket
import ssl
import subprocess

import httplib2
import pytest
from googleapiclient.errors import HttpError

from backend.retry_policy import (MAX_ATTEMPTS, RETRY_BACKOFF_SECONDS,
                                  PreRequestNetworkError, classify_error, next_backoff)
from backend.youtube_uploader import UploadOutcomeUncertain


def http_error(status, reason=None):
    body = json.dumps({'error': {'errors': [{'reason': reason}]}}).encode()
    return HttpError(httplib2.Response({'status': str(status)}), body)


def test_pre_request_network_retryable():
    assert classify_error(PreRequestNetworkError('connection failed')) == 'retryable'


@pytest.mark.parametrize('error', [socket.timeout(), ConnectionResetError(), ssl.SSLError(), subprocess.TimeoutExpired('upload', 5), UploadOutcomeUncertain('unknown')])
def test_post_request_network_uncertain(error):
    assert classify_error(error) == 'uncertain'


def test_unknown_5xx_uncertain():
    assert classify_error(http_error(503)) == 'uncertain'


@pytest.mark.parametrize('status,reason,expected', [(403, 'quotaExceeded', 'quota'), (403, 'rateLimitExceeded', 'quota'), (429, 'rateLimitExceeded', 'quota'), (400, 'invalid', 'fatal'), (401, None, 'fatal'), (403, 'forbidden', 'fatal')])
def test_quota_and_fatal(status, reason, expected):
    assert classify_error(http_error(status, reason)) == expected


def test_unrecognised_is_uncertain():
    assert classify_error(ValueError('unknown')) == 'uncertain'
    assert classify_error(http_error(404)) == 'uncertain'


def test_backoff():
    assert MAX_ATTEMPTS == 3
    assert RETRY_BACKOFF_SECONDS == (60, 120)
    assert [next_backoff(i) for i in (1, 2, 3)] == [60, 120, None]
    with pytest.raises(ValueError):
        next_backoff(0)
