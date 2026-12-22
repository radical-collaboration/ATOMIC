"""Unit tests for the broker-hosted ``atomic_campaign`` plugin.

Mounted the way ``radical.orbit/tests/unittests/test_plugin_task_dispatcher
.py`` mounts the dispatcher: a bare ``FastAPI()`` carrying the broker state
attributes, the plugin constructed on it, and a ``starlette`` ``TestClient``
over ``plugin._app``.  The federation is faked -- either through the
``fed_api`` seam (the happy paths) or by giving the real ``_FederationAPI`` a
plugin host that hosts nothing (the "no federation" path the demo broker
shows).
"""

import asyncio
import json
import time

from pathlib import Path

import pytest

from fastapi import FastAPI, HTTPException
from starlette.testclient import TestClient

from atomic_wm.campaign.runner  import (FederationCallError, TaskNotFound,
                                        REASON_NOT_STARTED,
                                        REASON_NO_RESOURCE,
                                        REASON_NO_RESOURCES_JOINED,
                                        REASON_NO_STATUS)
from atomic_wm.campaign.state   import REASON_INTERRUPTED
from atomic_wm.plugins.campaign import PluginAtomicCampaign, _FederationAPI

from test_runner import FakeFederation, _envelope, _spec       # noqa: I100

NS = '/atomic_campaign'


# ---------------------------------------------------------------------------
class FakeHost:
    """Stand-in for ``BrokerPluginHost``: a plugin registry + handle_request.

    A response entry may be a plain dict (200), a ``(status, dict)`` pair, or
    an ``HTTPException`` to raise -- the three shapes the real host produces.
    """

    def __init__(self, plugins=None, responses=None):
        self.plugins   = plugins or {}
        self.responses = responses or {}
        self.calls     = []
        self.notified  = []

    async def handle_request(self, method, path, headers, body_bytes,
                             query_string=''):
        self.calls.append((method, path, body_bytes))
        from starlette.responses import JSONResponse
        entry = self.responses.get((method, path), {})
        if isinstance(entry, HTTPException):
            raise entry
        if isinstance(entry, tuple):
            status, body = entry
            return JSONResponse(body, status_code=status)
        return JSONResponse(entry)

    async def send_notification(self, plugin, topic, data):
        self.notified.append((plugin, topic, data))


# ---------------------------------------------------------------------------
def _make_plugin(tmp_path, fed=None, host=None, **kwargs):
    """Build the plugin on a broker-shaped app; return (app, plugin)."""

    app = FastAPI()
    app.state.endpoint_name    = 'broker'
    app.state.is_broker        = True
    app.state.broker_url       = 'https://localhost:9999'
    app.state.broker_caller    = None
    app.state.broker_tap       = None
    app.state.endpoint_service = host if host is not None else FakeHost()

    kwargs.setdefault('poll_interval_sec', 0.01)
    kwargs.setdefault('poll_max_interval_sec', 0.01)
    plugin = PluginAtomicCampaign(app,
                                  state_root=Path(tmp_path) / 'state',
                                  store_root=Path(tmp_path) / 'store',
                                  fed_api=fed, **kwargs)
    return app, plugin


_OPEN_CLIENTS = []


def _request(plugin):
    """A TestClient whose event loop *persists across requests*.

    Without the context manager starlette builds (and tears down) one portal
    -- i.e. one event loop -- per request, which would kill the campaign
    driver task the POST handler spawned.  The autouse fixture below closes
    the clients again at the end of each test.
    """

    client = TestClient(plugin._app)
    client.__enter__()
    _OPEN_CLIENTS.append(client)
    return client


@pytest.fixture(autouse=True)
def _close_clients():
    yield
    while _OPEN_CLIENTS:
        try:
            _OPEN_CLIENTS.pop().__exit__(None, None, None)
        except Exception:                                     # noqa: BLE001
            pass


def _submit(client, sweep=None, spec=None):
    body = {'workflow': spec or _spec(), 'sweep': sweep or {'temperature':
                                                            [300, 600]}}
    return client.post('%s/campaigns/default' % NS, json=body)


def _wait_terminal(client, cid, timeout=10.0):
    """Poll the campaign route until the driver has finished."""

    deadline = time.time() + timeout
    while time.time() < deadline:
        camp = client.get('%s/campaign/default/%s' % (NS, cid)).json()
        if camp['state'] in ('DONE', 'FAILED', 'CANCELED', 'INTERRUPTED'):
            return camp
        time.sleep(0.02)
    raise AssertionError('campaign %s did not finish' % cid)


def _fed(tmp_path):
    return FakeFederation(tmp_path, plans={
        'md'   : {'outputs': {'md.json': _envelope('simulation', 1)},
                  'resource': 'res-a'},
        'train': {'outputs': {'model.json': _envelope('ml_training', 2)},
                  'resource': 'res-b'}})


# ---------------------------------------------------------------------------
class TestPluginBasics:

    def test_is_enabled_on_the_broker_and_service_endpoints(self):
        from unittest.mock import patch
        with patch('radical.orbit.utils.host_role') as m:
            for role in ('broker', 'login', 'standalone'):
                m.return_value = {'role': role}
                assert PluginAtomicCampaign.is_enabled(FastAPI()) is True
            # a pilot never steers campaigns
            m.return_value = {'role': 'compute'}
            assert PluginAtomicCampaign.is_enabled(FastAPI()) is False

    def test_not_in_any_default_plugin_set(self):
        # an endpoint hosts it only with an explicit --plugins
        assert PluginAtomicCampaign.default_roles == ()

    def test_routes_are_registered(self, tmp_path):
        app, plugin = _make_plugin(tmp_path)
        pats = [pat.pattern for _, pat, _, _ in app.state.direct_routes]
        for frag in ('atomic_campaign/campaigns/',
                     'atomic_campaign/campaign/',
                     'atomic_campaign/results/',
                     'atomic_campaign/cancel/',
                     'atomic_campaign/store/',
                     'atomic_campaign/health'):
            assert any(frag in p for p in pats), 'route %s missing' % frag

    def test_health_and_version(self, tmp_path):
        _, plugin = _make_plugin(tmp_path)
        client = _request(plugin)
        health = client.get('%s/health' % NS)
        assert health.status_code == 200
        assert health.json()['plugin'] == 'atomic_campaign'
        assert client.get('%s/version' % NS).json()['version'] \
            == PluginAtomicCampaign.version

    def test_ui_module_points_at_the_packaged_js(self, tmp_path):
        path = PluginAtomicCampaign.ui_module
        # P5 ships the file; if it is absent the attribute must be None,
        # never a broken path (BrokerPluginHost would silently skip it)
        if path is not None:
            assert Path(path).is_file()
            assert Path(path).name == 'atomic_campaign.js'

    def test_default_session_is_created_on_demand(self, tmp_path):
        _, plugin = _make_plugin(tmp_path)
        client = _request(plugin)
        assert client.get('%s/campaigns/default' % NS).status_code == 200
        assert 'default' in plugin._sessions

    def test_unknown_session_is_404(self, tmp_path):
        _, plugin = _make_plugin(tmp_path)
        r = _request(plugin).get('%s/campaigns/nope' % NS)
        assert r.status_code == 404


# ---------------------------------------------------------------------------
class TestSubmit:

    def test_submit_returns_the_planned_campaign(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        r = _submit(client)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body['state'] == 'RUNNING'
        assert body['campaign_id'].startswith('cmp-')
        assert len(body['workflows']) == 2
        assert [s['name'] for s in body['workflows'][0]['stages']] \
            == ['md', 'train']
        _wait_terminal(client, body['campaign_id'])

    def test_campaign_runs_to_done_and_collects(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        cid  = _submit(client).json()['campaign_id']
        camp = _wait_terminal(client, cid)

        assert camp['state'] == 'DONE'
        assert all(wf['state'] == 'DONE' for wf in camp['workflows'])
        stages = camp['workflows'][0]['stages']
        assert [s['resource'] for s in stages] == ['res-a', 'res-b']
        assert stages[0]['task_id'].startswith(cid)

        results = client.get('%s/results/default/%s' % (NS, cid)).json()
        assert len(results['workflows']) == 2
        assert results['workflows'][0]['metrics']['md']['type'] \
            == 'simulation'
        assert results['workflows'][0]['metrics']['train']['type'] \
            == 'ml_training'

    def test_list_shows_the_campaign_summary(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        cid = _submit(client).json()['campaign_id']
        _wait_terminal(client, cid)

        body = client.get('%s/campaigns/default' % NS).json()
        assert isinstance(body['campaigns'], list)
        entry = body['campaigns'][0]
        assert entry['campaign_id'] == cid
        assert entry['n_workflows'] == 2
        assert entry['name'] == 'demo'
        assert isinstance(entry['started_at'], float)
        assert isinstance(entry['finished_at'], float)

    def test_store_route_lists_the_collected_files(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        cid = _submit(client).json()['campaign_id']
        _wait_terminal(client, cid)

        layout = client.get('%s/store/default' % NS).json()
        assert layout['root'].endswith('store')
        entry = layout['campaigns'][0]
        assert entry['campaign_id'] == cid
        files = entry['workflows'][0]['stages'][0]['files']
        assert {f['name'] for f in files} == {'md.json', 'manifest.json'}

    def test_bad_spec_is_a_400(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        r = client.post('%s/campaigns/default' % NS,
                        json={'workflow': {'name': 'x', 'stages': []}})
        assert r.status_code == 400
        assert 'stages' in r.json()['detail']

    def test_missing_workflow_is_a_400(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        r = _request(plugin).post('%s/campaigns/default' % NS, json={})
        assert r.status_code == 400

    def test_unknown_placeholder_is_a_400(self, tmp_path):
        spec = _spec()
        spec['stages'][0]['cmd'] = ['atomic-fake-md', '{pressure}']
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        r = _request(plugin).post('%s/campaigns/default' % NS,
                                  json={'workflow': spec,
                                        'sweep': {'temperature': [300]}})
        assert r.status_code == 400
        assert 'pressure' in r.json()['detail']

    def test_unknown_campaign_is_a_404(self, tmp_path):
        _, plugin = _make_plugin(tmp_path)
        client = _request(plugin)
        assert client.get('%s/campaign/default/nope' % NS).status_code == 404
        assert client.get('%s/results/default/nope' % NS).status_code == 404
        assert client.post('%s/cancel/default/nope' % NS).status_code == 404


# ---------------------------------------------------------------------------
class TestNoFederation:
    """The manual check: a broker without the federation plugin."""

    def test_campaign_fails_with_a_clear_reason(self, tmp_path):
        host = FakeHost(plugins={'task_dispatcher': object()})
        _, plugin = _make_plugin(tmp_path, host=host)   # real _FederationAPI
        client = _request(plugin)
        r = _submit(client)
        assert r.status_code == 200               # accepted, then fails

        camp = _wait_terminal(client, r.json()['campaign_id'])
        assert camp['state']  == 'FAILED'
        assert camp['reason'] == 'the resource federation is not available'
        # the on-screen reason carries no ORBIT vocabulary
        for word in ('plugin', 'broker', 'pilot', 'endpoint'):
            assert word not in camp['reason']
        assert all(wf['state'] == 'FAILED' for wf in camp['workflows'])

    def test_federation_api_raises_when_the_plugin_is_absent(self, tmp_path):
        app, _ = _make_plugin(tmp_path, host=FakeHost())
        api = _FederationAPI(app)
        assert api.has_plugin('federation') is False
        with pytest.raises(Exception) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {}))
        assert 'resource federation is not available' in str(exc.value)


# ---------------------------------------------------------------------------
class TestFederationAPICalls:
    """The in-process call shape (path, body, parsing)."""

    def _api(self, tmp_path, responses):
        host = FakeHost(plugins={'federation': object(),
                                 'task_dispatcher': object()},
                        responses=responses)
        app, _ = _make_plugin(tmp_path, host=host)
        return _FederationAPI(app), host

    def test_submit_posts_to_the_federation_route(self, tmp_path):
        api, host = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                {'task': {'task_id': 't1'}, 'resource': 'res-a',
                 'pool': 'fed-a', 'dispatcher_sid': 'sid-a'}})
        out = asyncio.run(api.submit({'task_id': 't1'}, {'cores': 2}))
        assert out['resource'] == 'res-a'
        method, path, body = host.calls[0]
        assert (method, path) == ('POST', '/federation/submit/default')
        assert json.loads(body) == {'task': {'task_id': 't1'},
                                    'requirements': {'cores': 2}}

    def test_task_lookup_uses_the_default_sid(self, tmp_path):
        api, host = self._api(tmp_path, {
            ('GET', '/federation/task/default/t1'): {'state': 'DONE'}})
        assert asyncio.run(api.task('t1'))['state'] == 'DONE'
        assert host.calls[0][1] == '/federation/task/default/t1'

    def test_the_submit_carries_the_inputs_and_no_dispatcher_staging(
            self, tmp_path):
        # inputs ride in the submit body; the dispatcher's stage_in route
        # is not part of the campaign path any more
        import base64
        api, host = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                {'task': {'task_id': 't1'}, 'pool': 'fed-cpu'}})
        task = {'task_id': 't1',
                'inputs_b64': {'md.json': base64.b64encode(b'hi').decode()}}
        asyncio.run(api.submit(task, {'cores': 2}))

        assert not hasattr(api, 'stage_in')
        assert [c[1] for c in host.calls] == ['/federation/submit/default']
        body = json.loads(host.calls[0][2])
        assert base64.b64decode(body['task']['inputs_b64']['md.json']) == b'hi'
        assert 'cwd' not in body['task']

    def test_stage_out_decodes_content_b64(self, tmp_path):
        import base64
        api, _ = self._api(tmp_path, {
            ('GET', '/task_dispatcher/stage_out/sid-a/t1/md.json'):
                {'content_b64': base64.b64encode(b'data').decode()}})
        assert asyncio.run(api.stage_out('sid-a', 't1', 'md.json')) == b'data'

    def test_stage_out_returns_none_when_absent(self, tmp_path):
        api, _ = self._api(tmp_path, {})
        assert asyncio.run(api.stage_out('sid-a', 't1', 'md.json')) is None
        api, _ = self._api(tmp_path, {
            ('GET', '/task_dispatcher/stage_out/sid-a/t1/md.json'):
                (404, {'detail': 'no such file: md.json'})})
        assert asyncio.run(api.stage_out('sid-a', 't1', 'md.json')) is None

    @pytest.mark.parametrize('status, detail', [
        (503, 'endpoint suspect'), (500, 'boom'),
        (410, '[task_dispatcher] shutting down')])
    def test_stage_out_raises_an_outage(self, tmp_path, status, detail):
        from atomic_wm.campaign.runner import is_transient
        api, _ = self._api(tmp_path, {
            ('GET', '/task_dispatcher/stage_out/sid-a/t1/md.json'):
                (status, {'detail': detail})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.stage_out('sid-a', 't1', 'md.json'))
        assert is_transient(exc.value)

    def test_staging_needs_a_broker_caller(self, tmp_path):
        api, _ = self._api(tmp_path, {})
        assert asyncio.run(api.staging_get('child', '/tmp/x')) is None
        # the campaign never pushes any more -- only pulls results back
        assert not hasattr(api, 'staging_put')

    def test_resources_unwraps_the_list(self, tmp_path):
        api, _ = self._api(tmp_path, {
            ('GET', '/federation/resources/default'):
                {'resources': [{'name': 'res-a'}]}})
        assert asyncio.run(api.resources()) == [{'name': 'res-a'}]


# ---------------------------------------------------------------------------
class TestErrorMapping:
    """Whatever the sibling plugins say must not reach the screen raw."""

    def _api(self, tmp_path, responses):
        host = FakeHost(plugins={'federation': object(),
                                 'task_dispatcher': object()},
                        responses=responses)
        app, _ = _make_plugin(tmp_path, host=host)
        return _FederationAPI(app), host

    def test_http_exception_from_the_host_is_mapped(self, tmp_path):
        # the real host raises HTTPException rather than returning a body
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                HTTPException(status_code=503, detail='dispatcher plugin '
                                                      'not hosted')})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {}))
        assert exc.value.reason == 'the stage could not be started'
        assert 'dispatcher' in exc.value.detail          # kept for the log
        assert 'dispatcher' not in exc.value.reason

    @pytest.mark.parametrize('status', [500, 502, 503])
    def test_a_5xx_submit_is_transient(self, tmp_path, status):
        # retried within the budget, like the same answer to a poll
        from atomic_wm.campaign.runner import is_transient
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                (status, {'detail': 'boom'})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {}))
        assert is_transient(exc.value)

    def test_409_no_resource_names_the_members_that_lost(self, tmp_path):
        # the phrase alone leaves the audience guessing what was missing,
        # so a small federation's per-member texts ride on the reason
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements: '
                                 'res-a lacks software lammps',
                       'reasons': {'res-a.cpu': 'software missing: lammps'}})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {'cores': 99}))
        assert exc.value.reason == '%s (res-a.cpu: software missing: lammps)' \
                                   % REASON_NO_RESOURCE
        assert 'lammps' in exc.value.detail

    def test_409_liveness_only_is_transient(self, tmp_path):
        # after a broker restart every member reads 'liveness is lost'
        # until its endpoint reconnects: wait that out, do not fail
        from atomic_wm.campaign.runner import is_transient
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements',
                       'reasons': {'a.cpu': 'liveness is lost',
                                   'b.cpu': 'liveness is suspect'}})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {'cores': 1}))
        assert is_transient(exc.value)
        assert 'liveness is lost' in exc.value.detail

    def test_409_liveness_and_a_mismatch_is_transient(self, tmp_path):
        # the member that fits may be the one still reconnecting
        from atomic_wm.campaign.runner import is_transient
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements',
                       'reasons': {'a.cpu': 'liveness is lost',
                                   'b.gpu': 'gpus 0 < 1'}})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {'gpus': 1}))
        assert is_transient(exc.value)
        assert exc.value.reason.startswith(REASON_NO_RESOURCE)
        assert 'a.cpu: liveness is lost' in exc.value.reason

    def test_a_big_federation_only_gets_a_count_on_screen(self, tmp_path):
        reasons = {'r%d.cpu' % n: 'gpus 0 < 1' for n in range(4)}
        api, _  = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements',
                       'reasons': reasons})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {'gpus': 1}))
        assert exc.value.reason == '%s (4 resources checked)' \
                                   % REASON_NO_RESOURCE
        # the list is not lost, it just does not fit on a card
        assert exc.value.detail.count('gpus 0 < 1') == 4

    def test_409_with_no_member_reasons_means_nothing_joined(self, tmp_path):
        # an empty `reasons` map is how the federation says it has no
        # members at all -- there is no requirement to go fix
        for body in ({'detail': 'no resource satisfies requirements',
                      'reasons': {}},
                     {'detail': 'no resource satisfies requirements'}):
            api, _ = self._api(tmp_path, {
                ('POST', '/federation/submit/default'): (409, body)})
            with pytest.raises(FederationCallError) as exc:
                asyncio.run(api.submit({'task_id': 't'}, {'cores': 1}))
            assert exc.value.reason == REASON_NO_RESOURCES_JOINED
            assert exc.value.detail == 'no resource satisfies requirements'

    def test_409_member_reasons_are_listed_in_the_detail(self, tmp_path):
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements',
                       'reasons': {'b.gpu': 'node_hours exhausted',
                                   'a.cpu': 'gpus 0 < 1',
                                   'c.cpu': {'gpus': [0, 1]}}})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't'}, {'gpus': 1}))
        # sorted by member id, `member: why` joined by '; ', non-strings
        # rendered as JSON -- the same list on screen and in the detail
        listed = ('a.cpu: gpus 0 < 1; b.gpu: node_hours exhausted; '
                  'c.cpu: {"gpus": [0, 1]}')
        assert exc.value.reason == '%s (%s)' % (REASON_NO_RESOURCE, listed)
        assert exc.value.detail == \
            'no resource satisfies requirements: %s' % listed

    def test_the_empty_federation_reason_reaches_the_campaign(self, tmp_path):
        # end to end: an empty federation must explain itself on the
        # campaign, not just on the stage that hit it
        host = FakeHost(plugins={'federation': object()}, responses={
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements',
                       'reasons': {}})})
        _, plugin = _make_plugin(tmp_path, host=host)
        client = _request(plugin)
        camp = _wait_terminal(client, _submit(client).json()['campaign_id'])
        assert camp['state'] == 'FAILED'
        assert camp['reason'] == "stage 'md': %s" % REASON_NO_RESOURCES_JOINED
        assert camp['workflows'][0]['reason'] == camp['reason']

    def test_404_task_lookup_raises_task_not_found(self, tmp_path):
        api, _ = self._api(tmp_path, {
            ('GET', '/federation/task/default/t1'):
                (404, {'detail': 'unknown task: t1'})})
        with pytest.raises(TaskNotFound) as exc:
            asyncio.run(api.task('t1'))
        assert exc.value.reason == REASON_NO_STATUS

    def test_other_task_errors_are_not_fatal_typed(self, tmp_path):
        api, _ = self._api(tmp_path, {
            ('GET', '/federation/task/default/t1'): (500, {'detail': 'boom'})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.task('t1'))
        assert not isinstance(exc.value, TaskNotFound)
        assert exc.value.reason == REASON_NO_STATUS

    @pytest.mark.parametrize('detail', [
        'no member satisfies the task requirements: software missing: lammps',
        "task needs 2 gpus; the largest pilot_size offering GPUs is "
        "'bridges.gpu/default' with 1 gpu/node -- requirements exceed "
        "every pilot_size",
    ])
    def test_a_400_placement_refusal_reads_as_no_resource(self, tmp_path,
                                                          detail):
        # the dispatcher answers 400 when no member of the class can
        # satisfy the shape or the software; to somebody watching the demo
        # that is the same thing as the federation's own 409
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'): (400, {'detail': detail})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't1'}, {'gpus': 1}))
        assert exc.value.reason == REASON_NO_RESOURCE
        assert exc.value.detail == detail

    @pytest.mark.parametrize('detail', [
        "body needs a 'task' object",
        'unknown requirement key: colour',
        '',
    ])
    def test_any_other_400_is_a_call_that_did_not_work(self, tmp_path,
                                                       detail):
        # a malformed body earns a 400 too; blaming the resources for it
        # would send whoever reads the screen looking in the wrong place
        api, _ = self._api(tmp_path, {
            ('POST', '/federation/submit/default'): (400, {'detail': detail})})
        with pytest.raises(FederationCallError) as exc:
            asyncio.run(api.submit({'task_id': 't1'}, {}))
        assert exc.value.reason == REASON_NOT_STARTED
        assert exc.value.detail == (detail or 'HTTP 400')

    def test_a_campaign_reason_never_carries_orbit_words(self, tmp_path):
        host = FakeHost(plugins={'federation': object()}, responses={
            ('POST', '/federation/submit/default'):
                (409, {'detail': 'no resource satisfies requirements'})})
        _, plugin = _make_plugin(tmp_path, host=host)
        client = _request(plugin)
        camp = _wait_terminal(client, _submit(client).json()['campaign_id'])
        texts = [camp['reason'] or '']
        for wf in camp['workflows']:
            texts.append(wf['reason'] or '')
            texts += [st['reason'] or '' for st in wf['stages']]
        for text in texts:
            for word in ('plugin', 'broker', 'pilot', 'endpoint',
                         'dispatcher'):
                assert word not in text, text


# ---------------------------------------------------------------------------
class TestStagingOverTheCaller:
    """The pilot-side staging path needs a broker caller; without one it is
    simply unavailable (collection falls through to the next source)."""

    def _api_with_caller(self, tmp_path, caller):
        app, _ = _make_plugin(tmp_path, host=FakeHost())
        app.state.broker_caller = caller
        return _FederationAPI(app)

    def test_get_reads_the_content_key(self, tmp_path):
        import base64

        class _Caller:
            def __init__(self):
                self.calls = []

            def call_threadsafe(self, dst, method, path, *, body=b'',
                                headers=None, timeout=None):
                import concurrent.futures
                self.calls.append((dst, method, path, body))
                fut = concurrent.futures.Future()
                if path.endswith('register_session'):
                    payload = {'sid': 'st.1'}
                elif '/staging/get/' in path:
                    payload = {'path': '/tmp/x/md.json', 'size': 2,
                               'content': base64.b64encode(b'hi').decode()}
                else:
                    payload = {'ok': True}
                fut.set_result({'status': 200, 'headers': {},
                                'body': json.dumps(payload).encode()})
                return fut

        caller = _Caller()
        api    = self._api_with_caller(tmp_path, caller)
        data   = asyncio.run(api.staging_get('fed-a_p1', '/tmp/x/md.json'))
        assert data == b'hi'
        paths = [c[2] for c in caller.calls]
        assert '/staging/register_session' in paths
        assert '/staging/get/st.1' in paths
        assert any(p.startswith('/staging/unregister_session') for p in paths)

    def test_a_failing_caller_is_not_fatal(self, tmp_path):
        class _Caller:
            def call_threadsafe(self, *args, **kwargs):
                raise RuntimeError("endpoint 'fed-a_p1' unknown")

        api = self._api_with_caller(tmp_path, _Caller())
        assert asyncio.run(api.staging_get('fed-a_p1', '/tmp/x')) is None


# ---------------------------------------------------------------------------
class TestShutdown:

    def test_a_running_campaign_becomes_interrupted(self, tmp_path):
        fed = FakeFederation(tmp_path, plans={
            'md': {'outputs': {'md.json': b'{}'},
                   'polls': [{'state': 'RUNNING'}]}})       # never finishes
        _, plugin = _make_plugin(tmp_path, fed=fed)
        client = _request(plugin)
        spec = _spec([_spec()['stages'][0]])
        cid  = client.post('%s/campaigns/default' % NS,
                           json={'workflow': spec,
                                 'sweep': {'temperature': [300]}}
                           ).json()['campaign_id']

        deadline = time.time() + 5
        while not fed.submits and time.time() < deadline:
            time.sleep(0.02)

        client.portal.call(plugin.shutdown)

        camp = plugin._campaigns[cid]
        assert camp.state  == 'INTERRUPTED'
        assert camp.reason == REASON_INTERRUPTED
        assert camp.workflows[0].state == 'INTERRUPTED'
        assert camp.workflows[0].stages[0].state == 'INTERRUPTED'
        assert plugin._drivers == {}

        # ... and it is on disk that way, so a restart shows it
        _, plugin2 = _make_plugin(tmp_path, fed=_fed(tmp_path))
        assert plugin2._campaigns[cid].state == 'INTERRUPTED'

    def test_a_submit_after_a_stop_is_refused(self, tmp_path):
        # nobody would stop a driver started now (RULE A)
        fed = FakeFederation(tmp_path, plans={
            'md': {'outputs': {'md.json': b'{}'},
                   'polls': [{'state': 'RUNNING'}]}})
        _, plugin = _make_plugin(tmp_path, fed=fed)
        client = _request(plugin)
        client.portal.call(plugin.on_host_stop)
        r = client.post('%s/campaigns/default' % NS,
                        json={'workflow': _spec([_spec()['stages'][0]]),
                              'sweep': {'temperature': [300]}})
        assert r.status_code == 503, r.text
        time.sleep(0.2)
        assert fed.submits == []
        assert plugin._drivers == {} and plugin._campaigns == {}

    def test_a_stop_during_the_submit_route_is_refused(self, tmp_path):
        # the stop lands while the route awaits (here: its body): the
        # check comes after the route's last await
        fed = FakeFederation(tmp_path)
        _, plugin = _make_plugin(tmp_path, fed=fed)
        client = _request(plugin)
        real = plugin._body

        async def _body(request):
            body = await real(request)
            await plugin.on_host_stop()
            return body

        plugin._body = _body
        r = client.post('%s/campaigns/default' % NS,
                        json={'workflow': _spec([_spec()['stages'][0]]),
                              'sweep': {'temperature': [300]}})
        assert r.status_code == 503, r.text
        time.sleep(0.2)
        assert fed.submits == []
        assert plugin._drivers == {} and plugin._campaigns == {}

    def test_shutdown_of_a_finished_campaign_keeps_its_state(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        cid = _submit(client).json()['campaign_id']
        _wait_terminal(client, cid)
        client.portal.call(plugin.shutdown)
        assert plugin._campaigns[cid].state == 'DONE'


# ---------------------------------------------------------------------------
class TestKnobsAndPruning:

    def test_bad_concurrency_is_a_400(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        r = _request(plugin).post(
            '%s/campaigns/default' % NS,
            json={'workflow': _spec(), 'sweep': {'temperature': [300]},
                  'max_concurrent_workflows': 0})
        assert r.status_code == 400
        assert 'max_concurrent_workflows' in r.json()['detail']

    def test_bad_timeout_is_a_400(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        r = _request(plugin).post(
            '%s/campaigns/default' % NS,
            json={'workflow': _spec(), 'sweep': {'temperature': [300]},
                  'stage_timeout_sec': 'soon'})
        assert r.status_code == 400
        assert 'stage_timeout_sec' in r.json()['detail']

    def test_finished_campaigns_are_capped(self, tmp_path):
        from atomic_wm.campaign.state import Campaign, prune_campaigns
        camps = []
        for idx in range(60):
            camp = Campaign(campaign_id='cmp-%02d' % idx, state='DONE')
            camp.finished_at = float(idx)
            camps.append(camp)
        camps.append(Campaign(campaign_id='cmp-live', state='RUNNING'))
        kept = prune_campaigns(camps, keep_terminal=50)
        ids  = {c.campaign_id for c in kept}
        assert len(kept) == 51
        assert 'cmp-live' in ids          # unfinished ones are never dropped
        assert 'cmp-59' in ids            # newest finished kept
        assert 'cmp-00' not in ids        # oldest dropped

    def test_a_campaign_with_pending_cancels_is_not_pruned(self, tmp_path):
        # the oldest finished campaign still owes ORBIT a cancel: it stays
        # until the drainer settled it, then it may go
        from atomic_wm.campaign.state import Campaign, prune_campaigns
        camps = []
        for idx in range(60):
            camp = Campaign(campaign_id='cmp-%02d' % idx, state='DONE')
            camp.finished_at = float(idx)
            camps.append(camp)
        camps[0].queue_cancel('t-old', 'fed')
        ids = {c.campaign_id for c in prune_campaigns(camps, 50)}
        assert 'cmp-00' in ids
        assert len(ids) == 51
        camps[0].unqueue_cancel('t-old')
        assert 'cmp-00' not in {c.campaign_id
                                for c in prune_campaigns(camps, 50)}


# ---------------------------------------------------------------------------
class TestCancelRoute:

    def test_cancel_marks_the_campaign(self, tmp_path):
        fed = FakeFederation(tmp_path, plans={
            'md': {'outputs': {'md.json': b'{}'},
                   'polls': [{'state': 'RUNNING'}]}})       # never finishes
        _, plugin = _make_plugin(tmp_path, fed=fed)
        client = _request(plugin)
        spec = _spec([_spec()['stages'][0]])
        cid  = client.post('%s/campaigns/default' % NS,
                           json={'workflow': spec,
                                 'sweep': {'temperature': [300]}}
                           ).json()['campaign_id']

        deadline = time.time() + 5
        while not fed.submits and time.time() < deadline:
            time.sleep(0.02)

        r = client.post('%s/cancel/default/%s' % (NS, cid))
        assert r.status_code == 200
        assert r.json()['canceled'] is True

        camp = _wait_terminal(client, cid)
        assert camp['state'] == 'CANCELED'

    def test_cancel_of_a_finished_campaign_is_a_no_op(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        cid = _submit(client).json()['campaign_id']
        _wait_terminal(client, cid)
        r = client.post('%s/cancel/default/%s' % (NS, cid))
        assert r.json()['canceled'] is False


# ---------------------------------------------------------------------------
class TestPersistenceAcrossRestart:

    def test_state_survives_and_running_becomes_interrupted(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        client = _request(plugin)
        cid = _submit(client).json()['campaign_id']
        _wait_terminal(client, cid)

        # a "restart": a second plugin instance over the same state root
        _, plugin2 = _make_plugin(tmp_path, fed=_fed(tmp_path))
        body = _request(plugin2).get('%s/campaigns/default' % NS).json()
        assert [c['campaign_id'] for c in body['campaigns']] == [cid]
        assert body['campaigns'][0]['state'] == 'DONE'

    def test_state_root_env_override(self, tmp_path, monkeypatch):
        from atomic_wm.campaign.state import (default_state_root,
                                              default_store_root)
        monkeypatch.setenv('ATOMIC_CAMPAIGN_STATE', str(tmp_path / 'cs'))
        monkeypatch.setenv('ATOMIC_STORE_ROOT',     str(tmp_path / 'st'))
        assert default_state_root() == tmp_path / 'cs'
        assert default_store_root() == tmp_path / 'st'

    def test_plugin_honours_the_env_overrides(self, tmp_path, monkeypatch):
        monkeypatch.setenv('ATOMIC_CAMPAIGN_STATE', str(tmp_path / 'cs'))
        monkeypatch.setenv('ATOMIC_STORE_ROOT',     str(tmp_path / 'st'))
        app = FastAPI()
        app.state.endpoint_name    = 'broker'
        app.state.is_broker        = True
        app.state.broker_caller    = None
        app.state.endpoint_service = FakeHost()
        plugin = PluginAtomicCampaign(app, fed_api=_fed(tmp_path))
        assert plugin._state_file == tmp_path / 'cs' / 'state.json'
        assert plugin.store.root  == tmp_path / 'st'


# ---------------------------------------------------------------------------
# hosted on a service endpoint (ep_cm): the remote federation API
# ---------------------------------------------------------------------------
class FakeRuntime:
    """Stand-in for ``EndpointRuntime``: a synchronous, blocking ``call``.

    Like the real one, ``call`` blocks on a future scheduled on the loop the
    plugin runs on -- so calling it ON that loop deadlocks (here: times out
    after 2 s and the test fails), and only a call from a thread works.
    """

    def __init__(self, responses=None, raises=None):
        self.responses = responses or {}
        self.raises    = raises
        self.calls     = []
        self.loop      = None

    def call(self, dst, method, path, *, body=b'', headers=None,
             timeout=None):
        import threading
        from radical.orbit.runtime_client import RuntimeResponse

        self.calls.append({'dst': dst, 'method': method, 'path': path,
                           'body': body, 'timeout': timeout,
                           'thread': threading.get_ident()})
        if self.loop is not None:
            async def _hop():
                return True
            asyncio.run_coroutine_threadsafe(_hop(), self.loop).result(2)
        if self.raises is not None:
            raise self.raises
        entry = self.responses.get((method, path), {})
        status, payload = entry if isinstance(entry, tuple) else (200, entry)
        return RuntimeResponse(status, {'content-type': 'application/json'},
                               json.dumps(payload).encode())


def _endpoint_app(runtime):
    app = FastAPI()
    app.state.endpoint_name    = 'ep_cm'
    app.state.is_broker        = False
    app.state.broker_url       = 'https://localhost:9999'
    app.state.endpoint_service = runtime
    return app


class TestRemoteFederationAPI:

    def _api(self, runtime):
        from atomic_wm.plugins.campaign import _RemoteFederationAPI
        return _RemoteFederationAPI(_endpoint_app(runtime))

    def test_the_host_role_picks_the_api(self, tmp_path):
        from atomic_wm.plugins.campaign import (_RemoteFederationAPI,
                                                make_federation_api)
        app = _endpoint_app(FakeRuntime())
        assert type(make_federation_api(app)) is _RemoteFederationAPI
        bapp, _ = _make_plugin(tmp_path)
        assert type(make_federation_api(bapp)) is _FederationAPI

    def test_calls_run_off_the_loop_with_a_timeout(self):
        import threading
        rt  = FakeRuntime({('POST', '/federation/submit/default'):
                           {'task': {'task_id': 't1'}, 'pool': 'fed-cpu',
                            'dispatcher_sid': 'fed'}})
        api = self._api(rt)

        async def _go():
            rt.loop = asyncio.get_running_loop()
            return await api.submit({'task_id': 't1', 'cmd': ['x']}, {})

        out = asyncio.run(_go())
        assert out['dispatcher_sid'] == 'fed'
        call = rt.calls[0]
        assert call['dst']     == 'broker'
        assert call['path']    == '/federation/submit/default'
        assert call['timeout'] == 15.0
        assert call['thread']  != threading.get_ident()
        assert json.loads(call['body'])['task']['task_id'] == 't1'

    def test_routes_of_task_cancel_resources_and_stage_out(self):
        import base64
        rt  = FakeRuntime({
            ('GET', '/federation/task/default/t1'): {'state': 'RUNNING'},
            ('POST', '/task_dispatcher/cancel/fed/t1'): {'ok': True},
            ('GET', '/federation/resources/default'):
                {'resources': [{'name': 'a'}]},
            ('GET', '/task_dispatcher/stage_out/fed/t1/o.json'):
                {'content_b64': base64.b64encode(b'hi').decode()}})
        api = self._api(rt)
        assert asyncio.run(api.task('t1'))['state'] == 'RUNNING'
        assert asyncio.run(api.cancel_task('fed', 't1')) is True
        assert asyncio.run(api.resources()) == [{'name': 'a'}]
        assert asyncio.run(api.stage_out('fed', 't1', 'o.json')) == b'hi'
        assert {c['dst'] for c in rt.calls} == {'broker'}
        assert {c['timeout'] for c in rt.calls} == {15.0}

    @pytest.mark.parametrize('exc', [ConnectionError('transport not up'),
                                     TimeoutError()])
    def test_transport_errors_reach_the_runner_as_transient(self, exc):
        from atomic_wm.campaign.runner import is_transient
        api = self._api(FakeRuntime(raises=exc))
        with pytest.raises(type(exc)) as got:
            asyncio.run(api.task('t1'))
        assert is_transient(got.value)

    @pytest.mark.parametrize('status, detail, transient', [
        (503, 'endpoint suspect',            True),
        (410, '[federation] shutting down',  True),
        (404, 'unknown session: fed',        True),
        (404, 'unknown task: t1',            False),
        (409, 'class has no members',        False)])
    def test_http_answers_are_classified(self, status, detail, transient):
        from atomic_wm.campaign.runner import is_transient
        api = self._api(FakeRuntime({('GET', '/federation/task/default/t1'):
                                     (status, {'detail': detail})}))
        with pytest.raises(FederationCallError) as got:
            asyncio.run(api.task('t1'))
        assert is_transient(got.value) is transient
        assert got.value.status == status

    def test_a_transient_submit_answer_is_retryable(self):
        from atomic_wm.campaign.runner import is_transient
        api = self._api(FakeRuntime({('POST', '/federation/submit/default'):
                                     (503, {'detail': 'replay pending'})}))
        with pytest.raises(FederationCallError) as got:
            asyncio.run(api.submit({'task_id': 't1', 'cmd': ['x']}, {}))
        assert is_transient(got.value)

    def test_a_cancel_during_an_outage_raises_transient(self):
        from atomic_wm.campaign.runner import is_transient
        api = self._api(FakeRuntime({('POST',
                                      '/task_dispatcher/cancel/fed/t1'):
                                     (404, {'detail':
                                            'unknown session: fed'})}))
        with pytest.raises(FederationCallError) as got:
            asyncio.run(api.cancel_task('fed', 't1'))
        assert is_transient(got.value)

    def test_a_cancel_of_an_unknown_task_is_settled(self):
        api = self._api(FakeRuntime({('POST',
                                      '/task_dispatcher/cancel/fed/t1'):
                                     (404, {'detail': 'unknown task: t1'})}))
        assert asyncio.run(api.cancel_task('fed', 't1')) is True

    def test_without_a_runtime_the_federation_is_unavailable(self):
        from atomic_wm.campaign.runner import FederationUnavailable
        api = self._api(object())                     # no `call`
        with pytest.raises(FederationUnavailable):
            asyncio.run(api.task('t1'))

    def test_staging_goes_to_the_pilot_endpoint_with_a_timeout(self):
        import base64

        class _StagingRuntime(FakeRuntime):
            def call(self, dst, method, path, **kw):
                if path.endswith('register_session'):
                    self.responses[(method, path)] = {'sid': 'st.1'}
                elif '/staging/get/' in path:
                    self.responses[(method, path)] = {
                        'path': '/tmp/x/md.json', 'size': 2,
                        'content': base64.b64encode(b'hi').decode()}
                return super().call(dst, method, path, **kw)

        rt   = _StagingRuntime()
        api  = self._api(rt)
        data = asyncio.run(api.staging_get('fed-a_p1', '/tmp/x/md.json'))
        assert data == b'hi'
        assert {c['dst'] for c in rt.calls} == {'fed-a_p1'}
        assert {c['timeout'] for c in rt.calls} == {120.0}
        paths = [c['path'] for c in rt.calls]
        assert '/staging/get/st.1' in paths

    def test_a_failing_staging_call_is_not_fatal(self):
        api = self._api(FakeRuntime(raises=RuntimeError('no such file')))
        assert asyncio.run(api.staging_get('fed-a_p1', '/tmp/x')) is None

    def test_a_lost_connection_during_staging_is_raised(self):
        # an outage, not a missing file: the runner retries it in budget
        api = self._api(FakeRuntime(raises=ConnectionError('gone')))
        with pytest.raises(ConnectionError):
            asyncio.run(api.staging_get('fed-a_p1', '/tmp/x'))


class TestPendingCancelsInThePlugin:

    def _orphaned_state(self, tmp_path):
        """A state file as a crashed CM leaves it: one stage RUNNING."""
        from atomic_wm.campaign.state import save_campaigns
        from atomic_wm.campaign.planner import SweepPlanner
        from atomic_wm.campaign.state import Campaign
        wfs  = SweepPlanner().expand(_spec([_spec()['stages'][0]]),
                                     {'temperature': [300]})
        camp = Campaign(campaign_id='cmp-old', workflows=wfs)
        st   = camp.workflows[0].stages[0]
        st.state, st.task_id, st.dispatcher_sid = 'RUNNING', 't-old', 'fed'
        save_campaigns(Path(tmp_path) / 'state' / 'state.json', [camp])

    def test_a_restart_cancels_the_orphaned_tasks(self, tmp_path):
        self._orphaned_state(tmp_path)
        fed = FakeFederation(tmp_path)
        _, plugin = _make_plugin(tmp_path, fed=fed, drain_interval_sec=0.01)
        assert plugin._campaigns['cmp-old'].state == 'INTERRUPTED'
        client = _request(plugin)
        client.get('%s/campaigns/default' % NS)       # the loop is up

        deadline = time.time() + 5
        while not fed.cancels and time.time() < deadline:
            time.sleep(0.02)
        assert fed.cancels == [('fed', 't-old')]
        deadline = time.time() + 5
        while plugin._campaigns['cmp-old'].pending_cancels \
                and time.time() < deadline:
            time.sleep(0.02)
        assert plugin._campaigns['cmp-old'].pending_cancels == []

    def test_the_drainer_retries_until_the_federation_answers(self, tmp_path):
        self._orphaned_state(tmp_path)
        fed = FakeFederation(tmp_path)
        fed.cancel_errors = [ConnectionError('down')] * 3
        _, plugin = _make_plugin(tmp_path, fed=fed, drain_interval_sec=0.01)
        client = _request(plugin)
        client.portal.call(plugin.on_topology_change, {'broker': {}})

        deadline = time.time() + 5
        while not fed.cancels and time.time() < deadline:
            time.sleep(0.02)
        assert len(fed.cancel_calls) == 4
        assert fed.cancels == [('fed', 't-old')]

    def test_a_runner_that_sees_the_federation_again_wakes_the_drainer(
            self, tmp_path):
        # the drainer's first try fails and it would sleep for 100 s; a
        # runner whose poll gets through after an outage wakes it at once
        self._orphaned_state(tmp_path)
        fed = FakeFederation(tmp_path, plans={
            'md': {'outputs': {'md.json': _envelope('simulation', 1)},
                   'polls': [{'raise_exc': ConnectionError('down')},
                             {'state': 'DONE', 'exit_code': 0}]}})
        # a route only starts the drainer, it does not wake it: the GET's
        # try fails, and only the runner wakes it again
        fed.cancel_errors = [ConnectionError('down')]
        _, plugin = _make_plugin(tmp_path, fed=fed, drain_interval_sec=100)
        client = _request(plugin)
        client.get('%s/campaigns/default' % NS)       # starts the drainer
        deadline = time.time() + 5
        while not fed.cancel_calls and time.time() < deadline:
            time.sleep(0.02)
        assert fed.cancel_calls and not fed.cancels

        cid = client.post('%s/campaigns/default' % NS,
                          json={'workflow': _spec([_spec()['stages'][0]]),
                                'sweep': {'temperature': [300]}}
                          ).json()['campaign_id']
        deadline = time.time() + 5
        while plugin._campaigns[cid].state != 'DONE' \
                and time.time() < deadline:
            time.sleep(0.02)
        assert plugin._campaigns[cid].state == 'DONE'
        deadline = time.time() + 5
        while not fed.cancels and time.time() < deadline:
            time.sleep(0.02)
        assert fed.cancels == [('fed', 't-old')]
        assert len(fed.cancel_calls) == 2
        assert plugin._campaigns['cmp-old'].pending_cancels == []

    def test_routes_do_not_outpace_the_drain_interval(self, tmp_path):
        # the federation stays down and the UI polls every few ms: the
        # drainer still tries once per interval, not once per route
        self._orphaned_state(tmp_path)
        fed = FakeFederation(tmp_path)
        fed.cancel_errors = [ConnectionError('down')] * 1000
        _, plugin = _make_plugin(tmp_path, fed=fed, drain_interval_sec=0.4)
        client = _request(plugin)
        t0 = time.time()
        while time.time() < t0 + 1.0:
            client.get('%s/campaigns/default' % NS)
            time.sleep(0.02)
        # passes at ~0, 0.4 and 0.8 s
        assert 2 <= len(fed.cancel_calls) <= 3, len(fed.cancel_calls)

    def test_a_reconnect_wakes_a_sleeping_drainer(self, tmp_path):
        # the drainer's first try fails and it would sleep for 100 s; a
        # topology change (an endpoint reconnects) wakes it at once
        self._orphaned_state(tmp_path)
        fed = FakeFederation(tmp_path)
        fed.cancel_errors = [ConnectionError('down')]
        _, plugin = _make_plugin(tmp_path, fed=fed, drain_interval_sec=100)
        client = _request(plugin)
        client.get('%s/campaigns/default' % NS)       # starts the drainer
        deadline = time.time() + 5
        while not fed.cancel_calls and time.time() < deadline:
            time.sleep(0.02)
        assert fed.cancel_calls and not fed.cancels

        client.portal.call(plugin.on_topology_change, {})
        deadline = time.time() + 5
        while not fed.cancels and time.time() < deadline:
            time.sleep(0.02)
        assert fed.cancels == [('fed', 't-old')]

    def test_host_stop_interrupts_without_cancelling(self, tmp_path):
        fed = FakeFederation(tmp_path, plans={
            'md': {'outputs': {'md.json': b'{}'},
                   'polls': [{'state': 'RUNNING'}]}})
        _, plugin = _make_plugin(tmp_path, fed=fed)
        client = _request(plugin)
        cid = client.post('%s/campaigns/default' % NS,
                          json={'workflow': _spec([_spec()['stages'][0]]),
                                'sweep': {'temperature': [300]}}
                          ).json()['campaign_id']
        deadline = time.time() + 5
        while not fed.submits and time.time() < deadline:
            time.sleep(0.02)

        client.portal.call(plugin.on_host_stop)
        camp = plugin._campaigns[cid]
        assert camp.state == 'INTERRUPTED'
        assert fed.cancel_calls == []
        # queued, on disk, for the next start to cancel
        assert [e['task_id'] for e in camp.pending_cancels] == \
               ['%s-wf-000-md' % cid]

    def test_the_budget_comes_from_the_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv('ATOMIC_CAMPAIGN_UNREACHABLE_SEC', '42')
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        assert plugin._budget == 42.0
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path),
                                 unreachable_budget_sec=7)
        assert plugin._budget == 7.0


def test_unknown_planner_is_400(tmp_path):
    _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
    body = {'workflow': _spec(), 'planner': 'magic'}
    resp = _request(plugin).post('%s/campaigns/default' % NS, json=body)
    assert resp.status_code == 400
