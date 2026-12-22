"""The printer model taken from the name of a model driver (real names from "lpinfo -m")."""

from __future__ import annotations

import pytest

from app.main import model_from_driver


@pytest.mark.parametrize("driver, model", [
    ("HP LaserJet 1320 Series, hpcups 3.22.10", "HP LaserJet 1320 Series"),
    ("HP LaserJet 1320 Series pcl3, hpcups 3.22.10", "HP LaserJet 1320 Series pcl3"),
    ("Brother HL-2030 Foomatic/hl1250 (recommended)", "Brother HL-2030"),
    ("Epson Stylus Photo R300 - CUPS+Gutenprint v5.3.4", "Epson Stylus Photo R300"),
    ("Lexmark  MB2236adw", "Lexmark MB2236adw"),
    ("", ""),
])
def test_model_from_driver(driver, model):
    assert model_from_driver(driver) == model
