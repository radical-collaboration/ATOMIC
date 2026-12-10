#!/usr/bin/env python3
"""One ATOMIC demo take: the laptop control pane.

    take.py --run-dir DIR [--kill-at 30] [--outage 15] [--dry]

1. shows the federation (resources joined);
2. submits the grain-boundary campaign (AuCaM, goal: one frame in transition)
   and follows it until it ends;
3. submits the synthetic campaign (AuCaM cancels poor frames), kills the
   broker on radical.3 --kill-at seconds in, starts it again after
   --outage seconds, and follows the campaign through it to its end.

Every step prints the command it stands for, so the pane reads like a
session.  Timestamps of the steps go to DIR/marks.json for the storyboard.
"""
import argparse
import json
import os
import subprocess
import sys
import time

from atomic_wm.client import Client, ClientError
from atomic_wm.workload import gb_frame
from atomic_wm.workload.frames import synthetic_submit_body

R3 = 'radical.3'
MARKS = []


def mark(name):
    MARKS.append([name, time.time()])


def say(text='', end='\n'):
    sys.stdout.write(text + end)
    sys.stdout.flush()


def typed(cmd, pause=0.6):
    say('\x1b[1;32m$\x1b[0m ', end='')
    for ch in cmd:
        say(ch, end='')
        time.sleep(0.025)
    say()
    time.sleep(pause)


def resources(cl):
    rows = cl.fed_resources()
    say('%-11s %-8s %5s  %-8s %s' % ('RESOURCE', 'SITE', 'CORES', 'RUN/DONE', 'STATE'))
    for r in rows:
        u = r.get('usage') or {}
        live = r.get('liveness') or r.get('state') or '-'
        say('%-11s %-8s %5s  %3s/%-4s %s' % (
            r['name'], r.get('site', ''), (r.get('capabilities') or {}).get('cores', '-'),
            u.get('tasks_running', 0), u.get('tasks_done', 0), live))


ICON = {'DONE': '\x1b[32m✓\x1b[0m', 'RUNNING': '\x1b[33m▶\x1b[0m', 'SUBMITTED': '·',
        'PENDING': '·', 'STAGING': '▶', 'CANCELED': '\x1b[90m✗\x1b[0m',
        'SKIPPED': '\x1b[90m-\x1b[0m', 'FAILED': '\x1b[31m!\x1b[0m'}


def score_of(cl, cid, plan):
    out = {}
    try:
        res = cl.campaign_results(cid)
    except ClientError:
        return out
    stage, key = plan['score']['stage'], plan['score']['key'].split('.')
    for w in res.get('workflows') or []:
        doc = (w.get('metrics') or {}).get(stage)
        for k in key:
            doc = doc.get(k) if isinstance(doc, dict) else None
        if isinstance(doc, (int, float)):
            out[w['id']] = doc
    return out


def verdict(w, s, plan):
    if 'worse than' in str(w.get('reason') or ''):
        return '\x1b[31mpoor, cancelled\x1b[0m'
    if s is None:
        return ''
    band = plan.get('good_band')
    if band and band[0] <= s <= band[1]:
        return '\x1b[32min transition\x1b[0m'
    if plan.get('good_score') is not None and s >= plan['good_score']:
        return '\x1b[32mgood\x1b[0m'
    return 'scored'


def follow(cl, cid, title, hook=None, every=2.0):
    t0 = None
    while True:
        d = cl.campaign(cid)
        t0 = t0 or float(d.get('started_at') or d.get('created_at') or time.time())
        plan = d.get('aucam') or {}
        sc = score_of(cl, cid, plan) if plan else {}
        lines = ['\x1b[1m%s\x1b[0m  %s  %s  %3ds' % (title, cid, d['state'], time.time() - t0)]
        for w in d.get('workflows') or []:
            p = w.get('params') or {}
            name = 'frame %d' % p.get('frame', 0)
            tag = ('step %s' % p['step']) if 'step' in p else ('T=%s K' % p.get('temperature'))
            st = ' '.join('%s%s' % (ICON.get(s['state'], '?'), s['name']) for s in w['stages'])
            where = next((s.get('resource') for s in reversed(w['stages']) if s.get('resource')), '') or ''
            s = sc.get(w['id'])
            lines.append(' %-8s %-11s %-34s %-10s %6s %s' % (
                name, tag, st, where, '%.3f' % s if s is not None else '', verdict(w, s, plan)))
        if d['state'] not in ('RUNNING',):
            lines.append(' \x1b[1m→ %s\x1b[0m' % (d.get('reason') or d['state']))
        say('\x1b[H\x1b[J' + '\n'.join(lines))
        if hook:
            hook(time.time() - t0)
        if d['state'] != 'RUNNING':
            return d
        time.sleep(every)


def submit(cl, body):
    out = cl.campaign_submit(body['workflow'], body.get('sweep') or {},
                             planner=body.get('planner'), aucam=body.get('aucam'),
                             name=body.get('name'))
    return out['campaign_id']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--run-dir', required=True)
    ap.add_argument('--kill-at', type=float, default=30.0)
    ap.add_argument('--outage', type=float, default=15.0)
    ap.add_argument('--syn-frames', type=int, default=8)
    ap.add_argument('--hold', type=float, default=6.0)
    a = ap.parse_args()
    os.makedirs(a.run_dir, exist_ok=True)
    cl = Client()

    say('\x1b[H\x1b[J')
    mark('federation')
    typed('atomic-resources')
    resources(cl)
    time.sleep(a.hold)

    mark('gb_submit')
    say('\x1b[H\x1b[J')
    typed('cat gb-problem.json')
    gbp = {'problem': 'gb_transition', 'steps': [63000, 96000, 108000],
           'goal_frames': 1, 'cores': 8, 'name': 'gb-frames'}
    say(json.dumps(gbp))
    typed('atomic-campaign solve gb-problem.json')
    cid = cl.problem_submit(gbp)['campaign_id']
    say('campaign %s submitted' % cid)
    time.sleep(1.5)
    mark('gb_follow')
    follow(cl, cid, 'grain boundaries')
    mark('gb_done')
    time.sleep(a.hold)

    mark('syn_submit')
    say('\x1b[H\x1b[J')
    synp = {'problem': 'synthetic_steering', 'frames': a.syn_frames,
            'name': 'synthetic-frames'}
    typed('atomic-campaign solve synthetic-problem.json   # %d frames, cancel poor ones'
          % a.syn_frames)
    cid2 = cl.problem_submit(synp)['campaign_id']
    say('campaign %s submitted' % cid2)
    time.sleep(1.5)
    killed = {}

    def hook(t):
        if 'at' not in killed and t >= a.kill_at:
            killed['at'] = time.time()
            mark('broker_kill')
            subprocess.Popen(['ssh', '-o', 'BatchMode=yes', R3,
                              'atomic-t4/broker-restart.sh kill %d' % a.outage],
                             stdout=open(os.path.join(a.run_dir, 'restart.log'), 'w'),
                             stderr=subprocess.STDOUT)

    mark('syn_follow')
    while True:
        try:
            follow(cl, cid2, 'synthetic frames', hook)
            break
        except Exception as e:                                 # the outage
            say('\x1b[H\x1b[J\x1b[1msynthetic frames\x1b[0m  %s\n'
                ' \x1b[31mbroker on radical.3 is down\x1b[0m (%s) -- the '
                'campaign keeps running on ep_cm; waiting'
                % (cid2, type(e).__name__))
            if 'down' not in killed:
                killed['down'] = time.time()
                mark('broker_down')
            time.sleep(2)
    mark('syn_done')
    time.sleep(a.hold)
    json.dump({'marks': MARKS, 'gb': cid, 'syn': cid2},
              open(os.path.join(a.run_dir, 'marks.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
