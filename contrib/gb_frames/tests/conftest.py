
import os
import sys

# the source trees of this package and of atomic-wm, not installed copies
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))
sys.path.insert(0, os.path.abspath(os.path.join(_HERE, '..', '..', '..')))
