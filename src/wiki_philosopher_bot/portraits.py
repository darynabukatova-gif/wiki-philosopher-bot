"""Conservative, publication-independent Wikimedia portrait resolution.

P18 plus a sole matching Commons depicts statement establishes the automatic
association gate. Ambiguous files remain review-only. No canonical writes.
"""
import hashlib
import io
import os
import re
import tempfile
import time
import warnings
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup
from PIL import Image

from wiki_philosopher_bot.wikipedia_api import safe_request, get_session, get_request_headers

COMMONS = 'https://commons.wikimedia.org/w/api.php'
WIKIDATA = 'https://www.wikidata.org/w/api.php'
LICENSES = {'https://creativecommons.org/licenses/by/4.0/': 'CC-BY-4.0',
            'https://creativecommons.org/licenses/by/4.0': 'CC-BY-4.0',
            'https://creativecommons.org/licenses/by-sa/4.0/': 'CC-BY-SA-4.0',
            'https://creativecommons.org/licenses/by-sa/4.0': 'CC-BY-SA-4.0',
            'https://creativecommons.org/licenses/by/3.0/': 'CC-BY-3.0',
            'https://creativecommons.org/licenses/by/3.0': 'CC-BY-3.0',
            'https://creativecommons.org/licenses/by-sa/3.0/': 'CC-BY-SA-3.0',
            'https://creativecommons.org/licenses/by-sa/3.0': 'CC-BY-SA-3.0',
            'https://creativecommons.org/publicdomain/zero/1.0/': 'CC0-1.0'}
STATUSES = {'available', 'absent', 'temporary_failure', 'needs_review', 'rejected'}


def permitted_url(url, host):
    try:
        p = urlsplit(url)
        return p.scheme == 'https' and p.hostname == host and p.port in (None, 443) and not p.username and not p.password and not p.fragment
    except (ValueError, TypeError):
        return False


def validate_portrait(value, qid=None):
    errors = []
    if not isinstance(value, dict):
        return ['portrait must be an object']
    if value.get('status') not in STATUSES or not re.fullmatch(r'Q[1-9][0-9]*', str(value.get('qid', ''))):
        errors.append('invalid status or QID')
    if qid is not None and value.get('qid') != qid:
        errors.append('QID mismatch')
    try:
        if datetime.fromisoformat(value['retrieved_at']).utcoffset() is None:
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        errors.append('retrieved_at requires timezone')
    if value.get('status') == 'available':
        c = value.get('selected') or {}
        for field in ('file_title', 'creator', 'license_id', 'attribution', 'file_timestamp'):
            if not isinstance(c.get(field), str) or not c[field].strip():
                errors.append('missing ' + field)
        for field, hosts in [('source_url', ('upload.wikimedia.org',)), ('thumbnail_url', ('upload.wikimedia.org', 'thumb.wikimedia.org')), ('file_page_url', ('commons.wikimedia.org',))]:
            if not any(permitted_url(c.get(field), host) for host in hosts):
                errors.append('unsafe ' + field)
        if c.get('license_url') not in LICENSES or c.get('license_id') != LICENSES.get(c.get('license_url')):
            errors.append('unsupported license')
        if c.get('depicts') != [value.get('qid')] or not c.get('file_title', '').startswith('File:'):
            errors.append('unverified association')
    return errors


def _text(value):
    return BeautifulSoup(value, 'html.parser').get_text(' ', strip=True) if isinstance(value, str) else ''


def _claims(entity, prop):
    return [c['mainsnak']['datavalue']['value'] for c in entity.get('claims', entity.get('statements', {})).get(prop, [])
            if isinstance(c, dict) and c.get('rank') != 'deprecated' and c.get('mainsnak', {}).get('snaktype') == 'value']


class PortraitResolver:
    def __init__(self, limiter=None, request=safe_request):
        self.limiter, self.request = limiter, request
        self.cache = {}  # bounded run-local TTL cache, never canonical metadata

    def _json(self, url, params):
        result = self.request(url, params, limiter=self.limiter, timeout=10, max_retries=2)
        if not result.ok:
            raise requests.RequestException(result.error_reason)
        data = result.response.json()
        if not isinstance(data, dict) or 'error' in data:
            raise ValueError('malformed API response')
        return data

    def resolve(self, qid):
        if not re.fullmatch(r'Q[1-9][0-9]*', str(qid)):
            raise ValueError('verified canonical QID required')
        cached = self.cache.get(qid)
        if cached and time.monotonic() < cached[0]:
            import copy
            return copy.deepcopy(cached[1])
        result = {'schema_version': 1, 'qid': qid, 'status': 'needs_review', 'reason': '',
                  'retrieved_at': datetime.now(timezone.utc).isoformat(), 'candidates': [], 'selected': None}
        try:
            entity = self._json(WIKIDATA, {'action':'wbgetentities','ids':qid,'props':'claims','format':'json'})['entities'][qid]
            if entity.get('id') != qid or 'missing' in entity:
                raise ValueError('entity identity mismatch')
            candidates = list(dict.fromkeys(_claims(entity, 'P18')))
            result['candidates'] = candidates
            preferred = list(dict.fromkeys(
                c.get('mainsnak', {}).get('datavalue', {}).get('value')
                for c in entity.get('claims', {}).get('P18', [])
                if isinstance(c, dict) and c.get('rank') == 'preferred'
                and c.get('mainsnak', {}).get('snaktype') == 'value'
            ))
            if not candidates:
                result.update(status='absent', reason='no P18 claim')
            elif len(candidates) != 1 and len(preferred) != 1:
                result['reason'] = 'multiple P18 candidates require review'
            else:
                name = preferred[0] if preferred else candidates[0]
                if not isinstance(name, str) or not name.strip() or any(c in name for c in '|\n\r'):
                    raise ValueError('invalid file title')
                data = self._json(COMMONS, {'action':'query','titles':'File:'+name,'redirects':1,'prop':'imageinfo','iiprop':'url|size|mime|timestamp|extmetadata','iiurlwidth':640,'format':'json'})
                pages = list(data['query']['pages'].values())
                if len(pages) != 1:
                    raise ValueError('ambiguous file response')
                page = pages[0]
                if 'missing' in page:
                    result.update(status='absent', reason='Commons file missing')
                else:
                    info = page['imageinfo'][0]
                    meta = info['extmetadata']
                    media_id = 'M'+str(page['pageid'])
                    media = self._json(COMMONS, {'action':'wbgetentities','ids':media_id,'props':'claims','format':'json'})['entities'][media_id]
                    depicts = sorted(set(v['id'] for v in _claims(media, 'P180')))
                    raw = {k:v.get('value') for k,v in meta.items() if isinstance(v,dict)}
                    license_url = raw.get('LicenseUrl', '')
                    creator = _text(raw.get('Artist'))
                    credit = _text(raw.get('Credit'))
                    selected = {'file_title':page['title'],'commons_page_id':page['pageid'],
                        'source_url':info['url'],'thumbnail_url':info.get('thumburl', info['url']),
                        'file_page_url':info['descriptionurl'],'creator':creator,'license_url':license_url,
                        'license_id':LICENSES.get(license_url), 'attribution':' · '.join(filter(None,[creator,credit,_text(raw.get('Attribution'))])),
                        'file_timestamp':info['timestamp'],'depicts':depicts,'raw_attribution_metadata':raw,
                        'p18_claims':entity.get('claims',{}).get('P18',[])}
                    result['selected'] = selected
                    if depicts != [qid]:
                        result['reason'] = 'missing, ambiguous or mismatched depicts association'
                    elif license_url not in LICENSES or not creator:
                        result['reason'] = 'unsupported/unverifiable license or creator'
                    elif info.get('mime') not in ('image/jpeg','image/png'):
                        result.update(status='rejected',reason='unsupported media type')
                    else:
                        result.update(status='available',reason='P18 and sole Commons depicts association; supported attribution')
                        errors = validate_portrait(result, qid)
                        if errors:
                            result.update(status='rejected',reason='; '.join(errors))
        except requests.RequestException as exc:
            result.update(status='temporary_failure',reason=str(exc))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            result.update(status='needs_review',reason='invalid metadata: '+str(exc))
        if len(self.cache) >= 128:
            self.cache.clear()
        import copy
        self.cache[qid] = (time.monotonic() + (60 if result['status']=='temporary_failure' else 300), copy.deepcopy(result))
        return result


def validate_portrait_image(data, mime):
    """Verify the encoded format, dimensions and decodability of photo bytes."""
    if mime not in ("image/jpeg", "image/png"):
        raise ValueError("unsupported portrait media type")
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            width,height = image.size
            if width+height > 10000 or min(width,height)<=0 or max(width,height)/min(width,height)>20:
                raise ValueError('invalid dimensions')
            if Image.MIME.get(image.format) != mime:
                raise ValueError('MIME mismatch')
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
    return width, height


def download_portrait(metadata, cache_folder, session=None, limiter=None, max_bytes=5_000_000):
    """Download once into an explicit content-addressed cache; no HTTP redirects.

    Callers may retry temporary download failures before freezing publication.
    No request is made for absent/review-only portraits.
    """
    if validate_portrait(metadata) or metadata['status'] != 'available':
        raise ValueError('portrait is not available')
    url = metadata['selected']['thumbnail_url']
    if limiter:
        limiter.wait()
    with (session or get_session()).get(url, headers=get_request_headers(), timeout=(5,15), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise requests.RequestException('download HTTP '+str(response.status_code))
        mime = response.headers.get('Content-Type','').split(';')[0]
        if mime not in ('image/jpeg','image/png'):
            raise ValueError('invalid content type')
        if int(response.headers.get('Content-Length',0)) > max_bytes:
            raise ValueError('download too large')
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > max_bytes:
                raise ValueError('download too large')
    width, height = validate_portrait_image(data, mime)
    digest = hashlib.sha256(data).hexdigest()
    folder = Path(cache_folder); folder.mkdir(parents=True,exist_ok=True)
    path = folder / (digest + ('.jpg' if mime=='image/jpeg' else '.png'))
    # Publish a complete asset atomically, never exposing partial bytes.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=str(folder), delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(str(temporary), str(path))
        except FileExistsError:
            if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
                raise ValueError('cache corruption')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {'sha256':digest,'path':str(path),'mime':mime,'width':width,'height':height,'byte_count':len(data)}
