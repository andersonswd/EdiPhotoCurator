from datetime import datetime

from .config import GROUP_MAX_GAP_SECONDS, GROUP_MAX_HASH_DISTANCE


def _t(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _hash_distance(a, b):
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except (TypeError, ValueError):
        return 999


def sort_key(rec):
    return (rec.get("taken_at") or "", rec.get("display_name", "").lower())


def assign_groups(records, max_gap=GROUP_MAX_GAP_SECONDS, max_dist=GROUP_MAX_HASH_DISTANCE):
    """
    Agrupa fotos consecutivas (por horario de captura) que sao parecidas:
    intervalo curto E pHash proximo da foto anterior do grupo. Marca a mais
    nitida de cada grupo (is_best). So sugere: nada e rejeitado automaticamente.
    Preenche: group_id (int|None), group_size, group_pos, is_best.
    """
    ordered = sorted(records, key=sort_key)
    groups, current = [], []
    for rec in ordered:
        if current:
            prev = current[-1]
            t1, t2 = _t(prev.get("taken_at")), _t(rec.get("taken_at"))
            close_in_time = (t1 and t2 and abs((t2 - t1).total_seconds()) <= max_gap)
            similar = _hash_distance(prev.get("phash"), rec.get("phash")) <= max_dist
            if close_in_time and similar:
                current.append(rec)
                continue
            groups.append(current)
        current = [rec]
    if current:
        groups.append(current)

    gid = 0
    for members in groups:
        if len(members) == 1:
            r = members[0]
            r.update(group_id=None, group_size=1, group_pos=1, is_best=True)
            continue
        gid += 1
        best = max(members, key=lambda r: r.get("sharpness_score") or 0.0)
        for pos, r in enumerate(members, start=1):
            r.update(group_id=gid, group_size=len(members), group_pos=pos,
                     is_best=(r is best))
    return ordered
