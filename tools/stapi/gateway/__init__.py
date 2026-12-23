"""VBox TV gateway. Keep the executable tree separate from mutable device state."""
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1]
