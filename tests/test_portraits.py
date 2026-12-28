import copy
import io
from types import SimpleNamespace
import pytest
from PIL import Image
from wiki_philosopher_bot.portraits import PortraitResolver, validate_portrait, download_portrait


def claim(value):
    return {'rank':'normal','mainsnak':{'snaktype':'value','datavalue':{'value':value}}}


@pytest.fixture
def responses():
    return [ {'entities':{'Q1':{'id':'Q1','claims':{'P18':[claim('Portrait.jpg')]}}}},
        {'query':{'pages':{'12':{'title':'File:Redirected.jpg','pageid':12,'imageinfo':[{
            'url':'https://upload.wikimedia.org/a.jpg','thumburl':'https://upload.wikimedia.org/thumb/a.jpg',
            'descriptionurl':'https://commons.wikimedia.org/wiki/File:Redirected.jpg','mime':'image/jpeg',
            'timestamp':'2026-01-01T00:00:00Z','extmetadata':{
                'Artist':{'value':'<a>Alice &amp; Bob</a>'},'Credit':{'value':'Source credit'},
                'LicenseUrl':{'value':'https://creativecommons.org/licenses/by/4.0/'}}}]}}}},
        {'entities':{'M12':{'claims':{'P180':[claim({'id':'Q1'})]}}}} ]


def resolver(responses):
    values=iter(responses)
    def request(*args,**kwargs):
        return SimpleNamespace(ok=True,response=SimpleNamespace(json=lambda:next(values)))
    return PortraitResolver(request=request)


def test_success_redirect_attribution_and_cache(responses):
    r=resolver(responses); result=r.resolve('Q1')
    assert result['status']=='available'
    assert result['selected']['creator']=='Alice & Bob'
    assert 'Source credit' in result['selected']['attribution']
    assert result['selected']['file_title']=='File:Redirected.jpg'
    assert not validate_portrait(result,'Q1')
    result['selected']['creator']='changed'
    assert r.resolve('Q1')['selected']['creator']=='Alice & Bob'


@pytest.mark.parametrize('case,status', [('missing','absent'),('multiple','needs_review'),('license','needs_review'),('creator','needs_review'),('depicts','needs_review'),('mime','rejected'),('url','rejected'),('malformed','needs_review'),('file_missing','absent')])
def test_exclusions(responses,case,status):
    if case=='missing': responses[0]['entities']['Q1']['claims']={}
    if case=='multiple': responses[0]['entities']['Q1']['claims']['P18'].append(claim('Other.jpg'))
    info=responses[1]['query']['pages']['12']['imageinfo'][0]
    if case=='license':info['extmetadata']['LicenseUrl']['value']=''
    if case=='creator':info['extmetadata']['Artist']['value']=''
    if case=='depicts':responses[2]['entities']['M12']['claims']['P180']=[claim({'id':'Q2'})]
    if case=='mime':info['mime']='image/svg+xml'
    if case=='url':info['thumburl']='http://localhost/private'
    if case=='malformed':responses[1]={}
    if case=='file_missing':responses[1]['query']['pages']['12']['missing']=''
    result=resolver(responses).resolve('Q1')
    assert result['status']==status
    # All exclusions leave regular text posting eligible: no publication changes.
    with pytest.raises(ValueError):download_portrait(result,'unused')


def test_http_failure():
    r=PortraitResolver(request=lambda *a,**k:SimpleNamespace(ok=False,error_reason='http_503'))
    assert r.resolve('Q1')['status']=='temporary_failure'


def test_download_bounds_and_content_addressed_cache(responses,tmp_path):
    meta=resolver(responses).resolve('Q1'); buffer=io.BytesIO();Image.new('RGB',(16,16)).save(buffer,format='JPEG'); data=buffer.getvalue()
    class Response:
        status_code=200; headers={'Content-Type':'image/jpeg'}
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def iter_content(self,n):yield data
    class Session:
        def get(self,*a,**k):
            assert k['allow_redirects'] is False
            return Response()
    asset=download_portrait(meta,tmp_path,session=Session())
    assert asset==download_portrait(meta,tmp_path,session=Session())
    with pytest.raises(ValueError,match='large'):download_portrait(meta,tmp_path,session=Session(),max_bytes=1)
    Response.headers={'Content-Type':'text/html'}
    with pytest.raises(ValueError,match='content type'):download_portrait(meta,tmp_path,session=Session())
    Response.headers={'Content-Type':'image/jpeg'}; data=b'not an image'
    with pytest.raises(Exception):download_portrait(meta,tmp_path,session=Session())


def test_reuses_http_retry_after():
    from wiki_philosopher_bot.wikipedia_api import safe_request
    calls=[]; sleeps=[]
    class Session:
        def get(self,*a,**k):
            calls.append(1)
            return SimpleNamespace(status_code=429 if len(calls)==1 else 200,headers={'Retry-After':'0'})
    result=safe_request('https://commons.wikimedia.org/w/api.php',session=Session(),sleep=sleeps.append,max_retries=2)
    assert result.ok and len(calls)==2 and sleeps==[0]


def test_invalid_qid_and_metadata_binding(responses):
    with pytest.raises(ValueError):resolver(responses).resolve('not-a-qid')
    value=resolver(responses).resolve('Q1')
    assert validate_portrait(value,'Q2')
    value['retrieved_at']='yesterday'
    assert validate_portrait(value)


def test_download_redirect_is_not_followed(responses,tmp_path):
    meta=resolver(responses).resolve('Q1')
    class Response:
        status_code=302
        def __enter__(self):return self
        def __exit__(self,*args):pass
    class Session:
        def get(self,*a,**k):
            assert not k['allow_redirects']
            return Response()
    import requests
    with pytest.raises(requests.RequestException):download_portrait(meta,tmp_path,session=Session())


def test_commons_statements_and_thumbnail_host(responses):
    media=responses[2]['entities']['M12']
    media['statements']=media.pop('claims')
    responses[1]['query']['pages']['12']['imageinfo'][0]['thumburl']='https://thumb.wikimedia.org/wikipedia/commons/thumb/a.jpg'
    result=resolver(responses).resolve('Q1')
    assert result['status']=='available'
    assert result['selected']['depicts']==['Q1']
    assert not validate_portrait(result,'Q1')


def test_unique_preferred_candidate_still_requires_full_validation(responses):
    preferred=responses[0]['entities']['Q1']['claims']['P18'][0]
    preferred['rank']='preferred'
    responses[0]['entities']['Q1']['claims']['P18'].append(claim('Other.jpg'))
    assert resolver(copy.deepcopy(responses)).resolve('Q1')['status']=='available'
    responses[2]['entities']['M12']['claims']['P180']=[claim({'id':'Q2'})]
    assert resolver(responses).resolve('Q1')['status']=='needs_review'


def test_multiple_preferred_remains_ambiguous(responses):
    first=responses[0]['entities']['Q1']['claims']['P18'][0];first['rank']='preferred'
    second=claim('Other.jpg');second['rank']='preferred'
    responses[0]['entities']['Q1']['claims']['P18'].append(second)
    assert resolver(responses).resolve('Q1')['status']=='needs_review'


def test_commons_license_url_without_trailing_slash(responses):
    responses[1]['query']['pages']['12']['imageinfo'][0]['extmetadata']['LicenseUrl']['value']='https://creativecommons.org/licenses/by-sa/4.0'
    result=resolver(responses).resolve('Q1')
    assert result['status']=='available'
    assert result['selected']['license_id']=='CC-BY-SA-4.0'


@pytest.mark.parametrize('kind', ['by', 'by-sa'])
@pytest.mark.parametrize('suffix', ['', '/'])
def test_unported_30_license_keeps_identity_and_attribution_gates(responses, kind, suffix):
    info = responses[1]['query']['pages']['12']['imageinfo'][0]
    info['extmetadata']['LicenseUrl']['value'] = 'https://creativecommons.org/licenses/{}/3.0{}'.format(kind, suffix)
    result = resolver(copy.deepcopy(responses)).resolve('Q1')
    assert result['status'] == 'available'
    assert result['selected']['license_id'] == 'CC-{}-3.0'.format(kind.upper())
    assert result['selected']['creator'] == 'Alice & Bob'
    assert not validate_portrait(result, 'Q1')
    responses[2]['entities']['M12']['claims']['P180'] = [claim({'id': 'Q2'})]
    assert resolver(responses).resolve('Q1')['status'] == 'needs_review'


def test_unsupported_ported_or_older_license_still_requires_review(responses):
    info = responses[1]['query']['pages']['12']['imageinfo'][0]
    for url in ('https://creativecommons.org/licenses/by-sa/3.0/us/',
                'https://creativecommons.org/licenses/by-sa/2.5/'):
        candidate = copy.deepcopy(responses)
        candidate[1]['query']['pages']['12']['imageinfo'][0]['extmetadata']['LicenseUrl']['value'] = url
        assert resolver(candidate).resolve('Q1')['status'] == 'needs_review'
