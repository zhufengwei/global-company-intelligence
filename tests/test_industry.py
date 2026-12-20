from app.industry import tags_for_sic
from app.ingest import normalize_name
def test_sic_tag(): assert "power_distribution_ecosystem" in tags_for_sic(["35130"])
def test_unknown_sic(): assert tags_for_sic(["99999"]) == []
def test_name_normalize(): assert normalize_name("A&B Engineering Ltd.")=="a b engineering ltd"
