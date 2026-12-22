"""Conservative capacity acceptance for full-device overwrite."""
def validate_capacity(evidence, logical_sector_size):
    if type(logical_sector_size) is not int or logical_sector_size not in (512, 4096):
        raise ValueError("Taille de secteur non qualifiee")
    keys = ("capacity", "visible_sectors", "native_sectors", "real_sectors")
    if any(type(evidence[k]) is not int or evidence[k] <= 0 for k in keys):
        raise ValueError("Capacite inconnue")
    visible = evidence["visible_sectors"]
    if not visible == evidence["native_sectors"] == evidence["real_sectors"]:
        raise PermissionError("HPA/DCO : capacite masquee")
    if evidence["hpa_present"] is not False or evidence["dco_present"] is not False:
        raise PermissionError("HPA/DCO non exclus")
    if visible * logical_sector_size != evidence["capacity"]:
        raise PermissionError("Capacite noyau et ATA divergentes")
    return evidence["capacity"]
