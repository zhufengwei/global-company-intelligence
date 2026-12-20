from app.sources.uk_bulk_csv import iter_companies_house_csv
def test_csv_parser(tmp_path):
    f=tmp_path/"x.csv"; f.write_text("CompanyName,CompanyNumber,CompanyStatus,CompanyCategory,IncorporationDate,SICCode.SicText_1\nExample Ltd,01234567,active,Private limited company,2020-01-02,35130 - Distribution\n",encoding="utf-8")
    row=next(iter_companies_house_csv(f)); assert row["registry_id"]=="01234567"; assert row["sic_codes"]==["35130"]
