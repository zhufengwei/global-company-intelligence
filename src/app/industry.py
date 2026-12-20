"""Conservative UK SIC discovery mappings; codes are filters, not proof of buyer intent."""

UK_SIC_SECTORS: dict[str, tuple[str, ...]] = {
    "35110": ("power_generation_supply_chain",),
    "35120": ("power_transmission_supply_chain",),
    "35130": ("power_distribution_supply_chain",),
    "43210": ("electrical_installation_channel",),
    "43220": ("heating_hvac_installation_channel", "heat_pump_channel"),
    "33120": ("industrial_machinery_repair_channel",),
    "71121": ("engineering_services",),
    "71122": ("engineering_services",),
    "71129": ("engineering_services",),
    "68320": ("property_facilities_buyer_influencer",),
}


def tags_for_sic_codes(codes: list[str] | None) -> list[str]:
    tags: set[str] = set()
    for code in codes or []:
        tags.update(UK_SIC_SECTORS.get(str(code), ()))
    return sorted(tags)


def normalize_company_name(name: str) -> str:
    return " ".join(name.casefold().replace("&", " and ").split())
