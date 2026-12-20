from app.sources.uk_bulk_csv import iter_companies_house_csv


def test_csv_parser_normalizes_sic_codes_and_address(tmp_path):
    source = tmp_path / "sample.csv"
    source.write_text(
        "CompanyName,CompanyNumber,CompanyStatus,CompanyCategory,IncorporationDate,"
        "RegAddress.AddressLine1,RegAddress.PostCode,SICCode.SicText_1\n"
        "Example Ltd,01234567,active,Private limited company,2020-01-02,"
        "High Street,AB1 2CD,35130 - Distribution of electricity\n",
        encoding="utf-8",
    )
    row = next(iter_companies_house_csv(source))
    assert row["registry_id"] == "01234567"
    assert row["sic_codes"] == ["35130"]
    assert row["registered_address"]["addressline1"] == "High Street"


def test_csv_schema_is_validated(tmp_path):
    source = tmp_path / "bad.csv"
    source.write_text("name,id\nExample,1\n", encoding="utf-8")
    try:
        next(iter_companies_house_csv(source))
    except ValueError as error:
        assert "Unrecognized CSV schema" in str(error)
    else:
        raise AssertionError("Expected invalid CSV schema to fail")
