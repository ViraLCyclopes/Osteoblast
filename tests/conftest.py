import os
import sys

OSTEOBLAST = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if OSTEOBLAST not in sys.path:
    sys.path.insert(0, OSTEOBLAST)
