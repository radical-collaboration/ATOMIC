"""Science problem -> campaign: the translation and ``POST problems/{sid}``."""

import os
import sys

import pytest

from atomic_wm.campaign.problem import (GB_PATTERN, ProblemError,
                                        campaign_body)
from atomic_wm.workload.frames import synthetic_submit_body

# the grain-boundary workload is a separate package, used from its source tree
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', 'contrib', 'gb_frames'))
from atomic_gb import gb_frame  # noqa: E402

from test_plugin_campaign import (NS, _close_clients, _fed,  # noqa
                                  _make_plugin, _request)


# ---------------------------------------------------------------------------
class TestTranslation:

    def test_gb_transition_is_the_spec_body(self):
        body = campaign_body({'problem': 'gb_transition',
                              'steps': [63000, 96000, 108000],
                              'goal_frames': 1})
        assert body == gb_frame.submit_body(GB_PATTERN,
                                            [63000, 96000, 108000], goal=1)
        assert body['planner'] == 'aucam'
        assert body['aucam']['good_band'] == gb_frame.TRANSITION
        assert body['aucam']['goal_good_frames'] == 1
        assert body['aucam']['max_concurrent'] == 2

    def test_gb_transition_options(self):
        body = campaign_body({'problem': 'gb_transition', 'steps': [1, 2],
                              'pattern': 'f.{step}.cfg', 'cores': 8,
                              'name': 'gb-run'})
        ref  = gb_frame.submit_body('f.{step}.cfg', [1, 2], cores=8)
        ref['name'] = 'gb-run'
        assert body == ref
        assert 'goal_good_frames' not in body['aucam']

    def test_synthetic_steering_is_the_demo_body(self):
        assert campaign_body({'problem': 'synthetic_steering'}) == \
               synthetic_submit_body()
        body = campaign_body({'problem': 'synthetic_steering', 'frames': 8,
                              'seed': 3, 'goal_frames': 2, 'name': 'demo'})
        ref  = synthetic_submit_body(8, 3, goal_good_frames=2)
        ref['name'] = 'demo'
        assert body == ref

    @pytest.mark.parametrize('doc, text', [
        ({'problem': 'magic'},                        'unknown problem'),
        ({},                                          'unknown problem'),
        ([1, 2],                                      'JSON object'),
        ({'problem': 'gb_transition'},                'steps'),
        ({'problem': 'gb_transition', 'steps': []},   'steps'),
        ({'problem': 'gb_transition', 'steps': ['1']}, 'steps'),
        ({'problem': 'gb_transition', 'steps': [1],
          'goal_frames': 0},                          'goal_frames'),
        ({'problem': 'gb_transition', 'steps': [1],
          'pattern': 'no-placeholder'},               'pattern'),
        ({'problem': 'gb_transition', 'steps': [1],
          'budget': 3},                               'unknown key'),
        ({'problem': 'synthetic_steering', 'frames': True}, 'frames'),
        ({'problem': 'synthetic_steering', 'name': ''},     'name'),
        ({'problem': ['magic']},                      'unknown problem'),
        ({'problem': 'synthetic_steering', 'frames': 10 ** 8}, 'frames'),
        ({'problem': 'gb_transition',
          'steps': list(range(10001))},               'steps'),
    ])
    def test_rejects(self, doc, text):
        with pytest.raises(ProblemError, match=text):
            campaign_body(doc)


# ---------------------------------------------------------------------------
class TestRoute:

    def test_the_route_submits_the_translated_body(self, tmp_path,
                                                   monkeypatch):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        seen = []

        async def _submit(body):
            seen.append(body)
            return {'campaign_id': 'cmp-0001', 'name': body['name']}

        # the very path `campaigns/{sid}` takes after reading its body
        monkeypatch.setattr(plugin, '_submit', _submit)
        problem = {'problem': 'gb_transition', 'steps': [63000, 96000],
                   'goal_frames': 1, 'name': 'gb'}
        resp = _request(plugin).post('%s/problems/default' % NS,
                                     json=problem)
        assert resp.status_code == 200, resp.text
        assert resp.json()['campaign_id'] == 'cmp-0001'
        assert seen == [campaign_body(problem)]

    def test_campaigns_route_shares_the_submit_path(self, tmp_path,
                                                    monkeypatch):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        seen = []

        async def _submit(body):
            seen.append(body)
            return {'campaign_id': 'cmp-0002'}

        monkeypatch.setattr(plugin, '_submit', _submit)
        body = campaign_body({'problem': 'synthetic_steering', 'frames': 4})
        resp = _request(plugin).post('%s/campaigns/default' % NS, json=body)
        assert resp.status_code == 200, resp.text
        assert seen == [body]

    @pytest.mark.parametrize('problem', [{'problem': 'magic'},
                                         {'problem': 'gb_transition'},
                                         ['not', 'an', 'object']])
    def test_a_bad_problem_is_400(self, tmp_path, problem):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        resp = _request(plugin).post('%s/problems/default' % NS,
                                     json=problem)
        assert resp.status_code == 400
        assert plugin._campaigns == {}

    def test_an_unknown_session_is_404(self, tmp_path):
        _, plugin = _make_plugin(tmp_path, fed=_fed(tmp_path))
        resp = _request(plugin).post('%s/problems/nosuch' % NS,
                                     json={'problem': 'synthetic_steering'})
        assert resp.status_code == 404
