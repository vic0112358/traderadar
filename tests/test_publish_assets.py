import hashlib

from traderadar.publish import ASSET_DIR


def test_chart_library_is_pinned_and_intact():
    path = ASSET_DIR / "lightweight-charts.standalone.production.js"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest == "e21cc5caa0226ef30bd8549c50b9ef926615f2a4ee6b4e486353477a55f598cf"
    license_text = (ASSET_DIR / "LICENSE-lightweight-charts.txt").read_text()
    assert license_text.lstrip().startswith("Apache License")
