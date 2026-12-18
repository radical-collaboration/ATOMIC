"""``atomic-service`` -- run the ATOMIC campaign service.

Starts an orbit endpoint (``ep_cm`` by default) which hosts nothing but the
``atomic_campaign`` plugin: AuCaM plans and steers the campaigns there, and
the broker it connects to runs their tasks through its federation.  The
service offers no compute and never joins the federation.

The command stays in the foreground: it *becomes* the endpoint process, so
signals and the exit code are the endpoint's own.
"""

import argparse
import importlib.util
import os
import sys

from typing import Optional, Sequence

from .. import endpoint_proc
from ..client import BROKER_EP, CAMPAIGN_ENDPOINT_ENV, add_connection_args

TOOL         = 'atomic-service'
DEFAULT_NAME = 'ep_cm'
PLUGIN       = 'atomic_campaign'


# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """The ``atomic-service`` command line."""

    parser = argparse.ArgumentParser(
        prog=TOOL,
        description='run the ATOMIC campaign service next to an orbit broker '
                    '(in the foreground, until Ctrl-C)')

    add_connection_args(parser)

    parser.add_argument('--name', default=None,
                        help='endpoint name of the service; clients address '
                             'it with --campaign-endpoint (default $%s, then '
                             '%s)' % (CAMPAIGN_ENDPOINT_ENV, DEFAULT_NAME))
    parser.add_argument('--log-level', default='INFO',
                        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'],
                        help='log level of the service (default: INFO)')
    parser.add_argument('--endpoint-bin', default=None, metavar='PATH',
                        help='path of %s (default: the one installed next '
                             'to this command)' % endpoint_proc.ENDPOINT_SCRIPT)
    return parser


# ---------------------------------------------------------------------------
def error(msg: str) -> int:
    sys.stderr.write('%s: error: %s\n' % (TOOL, msg))
    return 2


def run(args: argparse.Namespace) -> int:
    """Replace this process by the service endpoint; return only on error."""

    url = args.broker or os.environ.get('RADICAL_ORBIT_BROKER_URL')
    if not url:
        return error('no broker: pass --broker or set '
                     '$RADICAL_ORBIT_BROKER_URL')

    name = args.name or os.environ.get(CAMPAIGN_ENDPOINT_ENV) or DEFAULT_NAME
    if name == BROKER_EP:
        return error('%r is the broker itself, pick another --name' % name)

    if importlib.util.find_spec('aucam') is None:
        sys.stderr.write('%s: warning: AuCaM is not installed, only sweep '
                         "campaigns will run (pip install "
                         "'atomic-wm[service]')\n" % TOOL)

    # `--token` is the CLI's name for it; child_env hands it to the endpoint
    # through the environment, never through argv
    token = args.token or os.environ.get('RADICAL_ORBIT_TOKEN')
    try:
        argv = endpoint_proc.command(name, url, cert=args.cert,
                                     plugins=PLUGIN,
                                     log_level=args.log_level,
                                     binary=args.endpoint_bin)
        env  = endpoint_proc.child_env(log_level=args.log_level, token=token)
        sys.stdout.write('%s: %s -> %s\n' % (TOOL, name, url))
        sys.stdout.flush()
        os.execve(argv[0], argv, env)
    except (endpoint_proc.EndpointError, OSError) as e:
        return error(str(e))
    return 0                                             # pragma: no cover


# ---------------------------------------------------------------------------
def main(argv: Optional[Sequence[str]] = None) -> int:
    """Console script entry point."""

    return run(build_parser().parse_args(argv))


if __name__ == '__main__':
    sys.exit(main())
