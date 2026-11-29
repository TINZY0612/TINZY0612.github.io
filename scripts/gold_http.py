"""Bounded HTTPS downloads with certificate verification on every code path."""
import hashlib
import json
import shutil
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request

MAX_BYTES = 4 * 1024 * 1024


def fetch(url, timeout=20):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.username or parsed.password:
        raise ValueError('A public HTTPS URL without credentials is required')
    request = urllib.request.Request(url, headers={'User-Agent': 'ZiYik-Gold-Research/1.1'})
    client = 'Python verified HTTPS'
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            if urllib.parse.urlsplit(response.url).scheme != 'https':
                raise ValueError('A source redirected away from HTTPS')
    except (ssl.SSLError, urllib.error.URLError, TimeoutError) as exc:
        reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
        if not isinstance(reason, (ssl.SSLCertVerificationError,TimeoutError)):
            raise
        # Windows Schannel can build a valid chain when the bundled OpenSSL
        # trust path cannot. This does not skip certificate or host validation.
        curl = shutil.which('curl.exe') or shutil.which('curl')
        if not curl:
            raise
        response = subprocess.run([curl, '--fail', '--silent', '--show-error',
            '--location', '--proto', '=https', '--proto-redir', '=https',
            '--max-time', str(timeout), '--max-filesize', str(MAX_BYTES),
            '--user-agent', 'ZiYik-Gold-Research/1.1', url],
            capture_output=True, timeout=timeout+5)
        if response.returncode:
            raise ValueError('Verified HTTPS client could not retrieve the source') from None
        raw = response.stdout
        client = 'curl verified HTTPS'
    if len(raw) > MAX_BYTES:
        raise ValueError('Source exceeded the response size limit')
    return raw, {'url': url, 'sha256': hashlib.sha256(raw).hexdigest(),
                 'bytes': len(raw), 'https_client': client}
