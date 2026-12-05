"""Video contract/compiler/API tests. Editor HTTP is MOCKED, not a live render."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.database import SessionLocal
from app.models import User, VideoAsset, VideoProject
from app.security import create_access_token
from app.services.editor import AbekyoConnector, EditorError
from app.video_schemas import EditingPlanIn, FrameSpec, VideoTemplateIn, contract_data


@pytest.fixture()
def configured(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, 'abekyo_enabled', True)
    monkeypatch.setattr(settings, 'abekyo_base_url', 'http://editor.test')
    return settings


def seed_asset(user_id, width=1920, height=1080, fps=30, kind='video'):
    with SessionLocal() as db:
        a = VideoAsset(user_id=user_id, editor_origin=get_settings().abekyo_base_url.rstrip('/'),
                       path=f'/uploads/{kind}/test.mp4', kind=kind, size=100,
                       media_metadata={'frame': {'width': width, 'height': height, 'fps': fps}, 'duration_seconds': 20})
        db.add(a)
        db.commit()
        return a.id


def make_project(client, headers, user_id, dimensions=(1920, 1080), source=None, fps=30, **overrides):
    w, h = dimensions
    asset_id = seed_asset(user_id, *(source or dimensions), fps=fps)
    t = client.post('/v1/video/templates', headers=headers, json={
        'name': 'Test ' + str(uuid4()), 'reference_frame': {'width': w, 'height': h, 'fps': fps},
    })
    assert t.status_code == 201, t.text
    plan = {'title': 'Test project', 'template_id': t.json()['id'],
            'clips': [{'asset_id': asset_id, 'start': 0, 'end': 5, 'reason': 'Reviewed event', 'confidence': 0.8}],
            'captions': [{'text': 'Hello', 'start': 0, 'end': 2}], 'accept_silent_source': True}
    plan.update(overrides)
    return client.post('/v1/video/projects', headers=headers, json=plan), plan


class Chunks(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data
        self.closed = False

    async def __aiter__(self):
        # Split NDJSON across bytes/events to exercise incremental decoder.
        for i in range(0, len(self.data), 7):
            yield self.data[i:i + 7]

    async def aclose(self):
        self.closed = True


@pytest.fixture()
def editor_mock(monkeypatch, configured):
    requests = []
    state = {'stream': b'{"type":"progress","progress":50}\n{"type":"done","videoUrl":"/uploads/output/done.mp4"}\n',
             'validation': 200}

    async def handler(request):
        requests.append(request)
        path = request.url.path
        if path == '/api/project/validate':
            return httpx.Response(state['validation'], json={'ok': True, 'summary': {'fps': 30}, 'warnings': []})
        if path == '/api/render':
            return httpx.Response(200, headers={'Content-Type': 'application/x-ndjson'}, stream=Chunks(state['stream']))
        if path == '/api/upload':
            return httpx.Response(200, json={'url': '/uploads/video/asset.mp4', 'type': 'video', 'size': 100})
        if path == '/uploads/output/done.mp4':
            return httpx.Response(200, content=b'fake-mp4-for-transport-test')
        raise AssertionError(f'Unexpected request {request.url}')

    def client(self):
        return httpx.AsyncClient(base_url=self.base, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(AbekyoConnector, 'client', client)
    return state, requests


@pytest.mark.parametrize(('width', 'height', 'ratio', 'orientation'), [
    (1080, 1920, '9:16', 'portrait'), (1920, 1080, '16:9', 'landscape'),
    (1080, 1080, '1:1', 'square'), (1024, 768, '4:3', 'landscape'),
])
def test_frame_detection(width, height, ratio, orientation):
    frame = FrameSpec(width=width, height=height, fps=60)
    assert frame.aspect_ratio == ratio
    assert frame.orientation == orientation
    template = VideoTemplateIn(name='reference', reference_frame=frame)
    assert VideoTemplateIn.model_validate(contract_data(template)) == template


@pytest.mark.parametrize('dimensions,ratio', [((1080, 1920), '9:16'), ((1920, 1080), '16:9'), ((1080, 1080), '1:1')])
def test_native_project_aspect_ratio(client, auth_headers, admin_user, configured, dimensions, ratio):
    response, _ = make_project(client, auth_headers, admin_user.id, dimensions)
    assert response.status_code == 201, response.text
    project = client.get(f"/v1/video/projects/{response.json()['id']}/native", headers=auth_headers).json()
    assert project['aspectRatio'] == ratio
    assert project['subtitles'][0]['positionYPercent'] == 85
    assert project['clips'][0]['index'] == 0
    assert project['clips'][0]['duration'] == 5
    assert 'startFrom' not in project['clips'][0]


@pytest.mark.parametrize('overrides,dimensions,source,fps,message', [
    ({}, (1024, 768), None, 30, 'cannot render reference ratio'),
    ({}, (1920, 1080), (1080, 1920), 30, 'ratio mismatch'),
    ({}, (1920, 1080), None, 60, 'accept_30fps'),
    ({'accept_silent_source': False}, (1920, 1080), None, 30, 'mutes source'),
])
def test_capability_gates(client, auth_headers, admin_user, configured, overrides, dimensions, source, fps, message):
    r, _ = make_project(client, auth_headers, admin_user.id, dimensions, source, fps, **overrides)
    assert r.status_code == 409
    assert message in r.json()['detail']


def test_approved_crop_and_fps(client, auth_headers, admin_user, configured):
    r, _ = make_project(client, auth_headers, admin_user.id, source=(1080, 1920), fps=60,
                        accept_cover_crop=True, accept_30fps=True)
    assert r.status_code == 201
    assert r.json()['warnings']


def test_start_trim_not_silently_ignored(client, auth_headers, admin_user, configured):
    _, plan = make_project(client, auth_headers, admin_user.id)
    plan['clips'][0]['start'] = 1
    r = client.post('/v1/video/projects', headers=auth_headers, json=plan)
    assert r.status_code == 409
    assert 'trim-in unsupported' in r.json()['detail']


def test_duration_and_captions_rejected(client, auth_headers, admin_user, configured):
    _, plan = make_project(client, auth_headers, admin_user.id)
    plan['clips'][0]['end'] = 21
    assert client.post('/v1/video/projects', headers=auth_headers, json=plan).status_code == 422
    plan['clips'][0]['end'] = 5
    plan['captions'][0]['end'] = 6
    assert client.post('/v1/video/projects', headers=auth_headers, json=plan).status_code == 422


@pytest.mark.parametrize('start,end', [(4, 2), (0, 0), (float('nan'), 2), (0, float('inf'))])
def test_invalid_timestamps(start, end):
    with pytest.raises(ValidationError):
        EditingPlanIn(title='test', template_id='test', clips=[{
            'asset_id': 'test', 'start': start, 'end': end, 'reason': 'reason', 'confidence': .5}])


def test_templates_crud_snapshot(client, auth_headers, admin_user, configured):
    response, plan = make_project(client, auth_headers, admin_user.id)
    identifier = plan['template_id']
    t = client.get(f'/v1/video/templates/{identifier}', headers=auth_headers).json()
    config = t['config']
    config['name'] = 'Renamed'
    config['category'] = 'HOK'
    assert client.put(f'/v1/video/templates/{identifier}', headers=auth_headers, json=config).status_code == 200
    duplicate = client.post(f'/v1/video/templates/{identifier}/duplicate', headers=auth_headers)
    assert duplicate.status_code == 201
    assert duplicate.json()['id'] != identifier
    assert duplicate.json()['config']['name'] == 'Renamed (copy)'
    assert client.delete(f'/v1/video/templates/{identifier}', headers=auth_headers).status_code == 204
    p = client.get(f"/v1/video/projects/{response.json()['id']}", headers=auth_headers).json()
    assert p['template_snapshot']['name'] != 'Renamed'
    assert client.get(f'/v1/video/templates/{identifier}', headers=auth_headers).status_code == 404


def test_cross_tenant_denied(client, auth_headers, admin_user, configured):
    r, plan = make_project(client, auth_headers, admin_user.id)
    with SessionLocal() as db:
        user = User(email=f'{uuid4()}@example.com', password_hash='unused', role='user')
        db.add(user)
        db.commit()
        headers = {'Authorization': 'Bearer ' + create_access_token(user.id, user.role)}
    for path in [f"/templates/{plan['template_id']}", f"/projects/{r.json()['id']}", f"/projects/{r.json()['id']}/native"]:
        assert client.get('/v1/video' + path, headers=headers).status_code == 404
    assert client.post('/v1/video/projects', headers=headers, json=plan).status_code == 404
    plan['template_id'] = client.post('/v1/video/templates', headers=headers, json={'name': 'other'}).json()['id']
    assert client.post('/v1/video/projects', headers=headers, json=plan).status_code == 404


def test_api_key_and_auth(client, api_key_headers):
    assert client.get('/v1/video/capabilities').status_code == 401
    assert client.get('/v1/video/capabilities', headers=api_key_headers).status_code == 200


def test_upload_and_metadata(client, auth_headers, editor_mock):
    metadata = {'frame': {'width': 1080, 'height': 1920, 'fps': 30}, 'duration_seconds': 10}
    r = client.post('/v1/video/assets', headers=auth_headers,
                    files={'file': ('source.mp4', b'mock-bytes', 'video/mp4')}, data={'metadata': json.dumps(metadata)})
    assert r.status_code == 201, r.text
    assert r.json()['metadata_provenance'] == 'caller_declared_not_probed'
    assert r.json()['kind'] == 'video'
    assert editor_mock[1][-1].url.path == '/api/upload'
    r = client.post('/v1/video/assets', headers=auth_headers,
                    files={'file': ('source.mp4', b'mock-bytes')}, data={'metadata': '{}'})
    assert r.status_code == 422


def test_upload_limit(client, auth_headers, editor_mock, monkeypatch):
    monkeypatch.setattr(get_settings(), 'max_upload_mb', 0)
    r = client.post('/v1/video/assets', headers=auth_headers, files={'file': ('source.mp4', b'x')},
                    data={'metadata': json.dumps({'frame': {'width': 1920, 'height': 1080, 'fps': 30}, 'duration_seconds': 10})})
    assert r.status_code == 413
    assert not editor_mock[1]


def test_render_and_download_transport(client, auth_headers, admin_user, editor_mock):
    r, _ = make_project(client, auth_headers, admin_user.id)
    identifier = r.json()['id']
    assert client.post(f'/v1/video/projects/{identifier}/render', headers=auth_headers).status_code == 409
    r = client.post(f'/v1/video/projects/{identifier}/render?approved=true', headers=auth_headers)
    assert r.status_code == 200
    events = [json.loads(line) for line in r.text.splitlines()]
    assert [e['type'] for e in events] == ['progress', 'done']
    p = client.get(f'/v1/video/projects/{identifier}', headers=auth_headers).json()
    assert p['status'] == 'COMPLETED' and p['progress'] == 100
    r = client.get(f'/v1/video/projects/{identifier}/download', headers=auth_headers)
    assert r.content == b'fake-mp4-for-transport-test'
    assert client.post(f'/v1/video/projects/{identifier}/render?approved=true', headers=auth_headers).status_code == 409
    assert sum(r.url.path == '/api/render' for r in editor_mock[1]) == 1


@pytest.mark.parametrize('data,status', [
    (b'{"type":"progress","progress":20}\n', 'UNKNOWN'),
    (b'invalid\n', 'UNKNOWN'),
    (b'{"type":"error","error":"secret-value"}\n', 'FAILED'),
    (b'{"type":"done","videoUrl":"https://evil.test/file"}\n', 'UNKNOWN'),
])
def test_render_errors(client, auth_headers, admin_user, editor_mock, data, status):
    editor_mock[0]['stream'] = data
    r, _ = make_project(client, auth_headers, admin_user.id)
    identifier = r.json()['id']
    r = client.post(f'/v1/video/projects/{identifier}/render?approved=true', headers=auth_headers)
    assert 'secret-value' not in r.text
    p = client.get(f'/v1/video/projects/{identifier}', headers=auth_headers).json()
    assert p['status'] == status
    assert not p['download_available']


def test_validation_failure_does_not_render(client, auth_headers, admin_user, editor_mock):
    editor_mock[0]['validation'] = 422
    r, _ = make_project(client, auth_headers, admin_user.id)
    r = client.post(f"/v1/video/projects/{r.json()['id']}/render?approved=true", headers=auth_headers)
    assert r.status_code == 422
    assert not any(r.url.path == '/api/render' for r in editor_mock[1])


def test_disabled_connector(configured, monkeypatch):
    monkeypatch.setattr(configured, 'abekyo_enabled', False)
    with pytest.raises(EditorError, match='disabled'):
        AbekyoConnector()


def test_origin_change_rejected(client, auth_headers, admin_user, configured, monkeypatch):
    r, _ = make_project(client, auth_headers, admin_user.id)
    monkeypatch.setattr(configured, 'abekyo_base_url', 'http://other-editor.test')
    r = client.post(f"/v1/video/projects/{r.json()['id']}/validate", headers=auth_headers)
    assert r.status_code == 409


def test_stale_status_recovery(client, auth_headers, admin_user, configured):
    r, _ = make_project(client, auth_headers, admin_user.id)
    identifier = r.json()['id']
    with SessionLocal() as db:
        db.query(VideoProject).filter_by(id=identifier).update({
            'status': 'RUNNING', 'updated_at': datetime.now(timezone.utc) - timedelta(hours=4)})
        db.commit()
    assert client.get(f'/v1/video/projects/{identifier}', headers=auth_headers).json()['status'] == 'UNKNOWN'


def test_adapter_timeout(configured, monkeypatch):
    async def handler(request):
        raise httpx.ReadTimeout('sensitive detail')
    monkeypatch.setattr(AbekyoConnector, 'client', lambda self: httpx.AsyncClient(
        base_url=self.base, transport=httpx.MockTransport(handler)))
    with pytest.raises(EditorError, match='timed out') as exc:
        asyncio.run(AbekyoConnector().validate({}))
    assert exc.value.status == 504
    assert 'sensitive detail' not in str(exc.value)


@pytest.mark.parametrize('body', [b'[]', b'{"type":"progress","progress":true}', b'{"type":"unknown"}'])
def test_bad_event(body):
    with pytest.raises(ValueError):
        AbekyoConnector._event(body)


def test_reference_fallback_and_unknown_ratio(client, auth_headers, admin_user, configured):
    asset_id = seed_asset(admin_user.id, 1080, 1920)
    template = client.post('/v1/video/templates', headers=auth_headers, json={'name': 'fallback'}).json()
    plan = {'title': 'fallback', 'template_id': template['id'], 'accept_silent_source': True,
            'clips': [{'asset_id': asset_id, 'end': 4, 'reason': 'chosen', 'confidence': 1}]}
    r = client.post('/v1/video/projects', headers=auth_headers, json=plan)
    assert r.status_code == 201
    native = client.get(f"/v1/video/projects/{r.json()['id']}/native", headers=auth_headers).json()
    assert native['aspectRatio'] == '9:16'
    assert any('No reference frame' in w for w in r.json()['warnings'])


def test_reference_asset_frame_conflict(client, auth_headers, admin_user, configured):
    a = seed_asset(admin_user.id, 1080, 1920, fps=60)
    r = client.post('/v1/video/templates', headers=auth_headers, json={'name': 'reference', 'reference_asset_id': a})
    assert r.status_code == 201
    assert r.json()['reference_summary']['aspect_ratio'] == '9:16'
    r = client.post('/v1/video/templates', headers=auth_headers, json={
        'name': 'conflict', 'reference_asset_id': a, 'reference_frame': {'width': 1920, 'height': 1080, 'fps': 30}})
    assert r.status_code == 422


def test_video_effect_not_silently_ignored(client, auth_headers, admin_user, configured):
    _, plan = make_project(client, auth_headers, admin_user.id)
    path = '/v1/video/templates/' + plan['template_id']
    t = client.get(path, headers=auth_headers).json()['config']
    t['image_effect'] = 'zoom'
    assert client.put(path, headers=auth_headers, json=t).status_code == 200
    r = client.post('/v1/video/projects', headers=auth_headers, json=plan)
    assert r.status_code == 409


def test_render_stream_close_marks_unknown(client, auth_headers, admin_user, editor_mock):
    from app.routers.video import render_project

    r, _ = make_project(client, auth_headers, admin_user.id)
    identifier = r.json()['id']

    async def scenario():
        with SessionLocal() as db:
            response = await render_project(identifier, approved=True, user=admin_user, db=db)
        event = await anext(response.body_iterator)
        assert json.loads(event)['type'] == 'progress'
        await response.body_iterator.aclose()

    asyncio.run(scenario())
    p = client.get(f'/v1/video/projects/{identifier}', headers=auth_headers).json()
    assert p['status'] == 'UNKNOWN'
    assert 'interrupted' in p['error']


def test_atomic_render_claim(client, auth_headers, admin_user, editor_mock):
    from app.routers.video import render_project
    from fastapi import HTTPException

    r, _ = make_project(client, auth_headers, admin_user.id)
    identifier = r.json()['id']

    async def scenario():
        # Claim while leaving the first stream open, then race another caller.
        with SessionLocal() as first, SessionLocal() as second:
            response = await render_project(identifier, approved=True, user=admin_user, db=first)
            with pytest.raises(HTTPException) as exc:
                await render_project(identifier, approved=True, user=admin_user, db=second)
            assert exc.value.status_code == 409
            # Start/close it to exercise normal cancellation cleanup.
            await anext(response.body_iterator)
            await response.body_iterator.aclose()

    asyncio.run(scenario())
    assert sum(r.url.path == '/api/render' for r in editor_mock[1]) == 1


def test_video_in_logical_backup(client, auth_headers, admin_user, configured):
    make_project(client, auth_headers, admin_user.id)
    r = client.get('/v1/admin/backup/export', headers=auth_headers)
    assert r.status_code == 200
    assert all(t in r.json()['tables'] for t in ('video_templates', 'video_assets', 'video_projects'))


def test_small_progress_event_is_not_buffered_until_done(configured, monkeypatch):
    class LiveStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"type":"progress","progress":5}\n'
            # A real render may spend seconds here. The consumer must receive
            # the short progress event without waiting for a 4 KB buffer.
            await asyncio.sleep(5)
            yield b'{"type":"done","videoUrl":"/uploads/output/test.mp4"}\n'

    monkeypatch.setattr(AbekyoConnector, 'client', lambda self: httpx.AsyncClient(
        base_url=self.base, transport=httpx.MockTransport(lambda request: httpx.Response(
            200, headers={'content-type': 'application/x-ndjson'}, stream=LiveStream()))))

    async def scenario():
        stream = AbekyoConnector().render({})
        event = await asyncio.wait_for(anext(stream), timeout=0.5)
        assert event == {'type': 'progress', 'progress': 5}
        await stream.aclose()
    asyncio.run(scenario())
