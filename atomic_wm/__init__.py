"""ATOMIC workflow manager on top of ``radical.orbit``.

Sub-packages:

* ``atomic_wm.workload`` -- synthetic ("fake") workload tools which stand
  in for the real scientific codes.  Stdlib only, see ``docs/workload.md``.
* ``atomic_wm.cli``      -- command line clients for the federation and
  campaign services (``atomic-join`` & friends), and
  ``atomic-service``, which runs the campaign service.
* ``atomic_wm.campaign`` -- plans and runs campaigns, with AuCaM or as a
  parameter sweep.
* ``atomic_wm.plugins``  -- the orbit plugin hosting it, registered through the ``radical.orbit.plugins`` entry-point group.
"""

__version__ = '0.1.0'
