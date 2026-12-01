"""시험용 아주 작은 OLE 복합 문서(CFB v3) 작성기 — 합성 .msg 를 만들 때만 쓴다.

간단히 하려고 모든 스트림을 4096바이트 이상으로 채워(작은 스트림 영역을 쓰지 않음) 일반 섹터에만 둔다.
tree: {"이름": bytes | {하위 이름: ...}}  (dict 는 저장소)
"""
from __future__ import annotations

import struct

SECT = 512
FREE, ENDOFCHAIN, FATSECT, NOSTREAM = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFF


def _key(name):
    return (len(name), name.upper())


def write_cfb(path: str, tree: dict):
    entries = [{"name": "Root Entry", "type": 5, "data": None, "kids": []}]

    def add(node, parent_idx):
        for name, val in node.items():
            idx = len(entries)
            if isinstance(val, dict):
                entries.append({"name": name, "type": 1, "data": None, "kids": []})
                entries[parent_idx]["kids"].append(idx)
                add(val, idx)
            else:
                data = bytes(val)
                if len(data) < 4096:
                    raise ValueError(f"{name}: 시험 작성기는 4096바이트 이상 스트림만 지원")
                entries.append({"name": name, "type": 2, "data": data, "kids": []})
                entries[parent_idx]["kids"].append(idx)
    add(tree, 0)
    for e in entries:
        e.update(left=NOSTREAM, right=NOSTREAM, child=NOSTREAM)

    def bst(idxs):
        if not idxs:
            return NOSTREAM
        idxs = sorted(idxs, key=lambda i: _key(entries[i]["name"]))
        mid = len(idxs) // 2
        root = idxs[mid]
        entries[root]["left"] = bst(idxs[:mid])
        entries[root]["right"] = bst(idxs[mid + 1:])
        return root
    for e in entries:
        if e["kids"]:
            e["child"] = bst(e["kids"])
    # 섹터 배치: 스트림 데이터 → 디렉터리 → FAT
    sectors, fat = [], []
    for e in entries:
        if e["type"] == 2:
            d = e["data"]
            n = -(-len(d) // SECT)
            e["start"] = len(sectors)
            for k in range(n):
                sectors.append(d[k * SECT:(k + 1) * SECT].ljust(SECT, b"\0"))
                fat.append(len(sectors) if k < n - 1 else ENDOFCHAIN)
        else:
            e["start"] = ENDOFCHAIN if e["type"] == 5 else 0
    dir_bytes = b""
    for e in entries:
        nm = (e["name"] + "\0").encode("utf-16-le")
        size = len(e["data"]) if e["type"] == 2 else 0
        dir_bytes += (nm.ljust(64, b"\0") + struct.pack("<HBB3I", len(nm), e["type"], 1, e["left"], e["right"], e["child"])
                      + b"\0" * 16 + b"\0" * 4 + b"\0" * 16 + struct.pack("<II", e["start"], size) + b"\0" * 4)
    dir_bytes = dir_bytes.ljust(-(-len(dir_bytes) // SECT) * SECT, b"\0")
    dir_start = len(sectors)
    nd = len(dir_bytes) // SECT
    for k in range(nd):
        sectors.append(dir_bytes[k * SECT:(k + 1) * SECT])
        fat.append(len(sectors) if k < nd - 1 else ENDOFCHAIN)
    nfat = 1
    while (len(sectors) + nfat) > nfat * (SECT // 4):
        nfat += 1
    if nfat > 109:
        raise ValueError("시험 작성기는 FAT 109섹터까지만")
    fat_start = len(sectors)
    fat += [FATSECT] * nfat
    fat += [FREE] * (nfat * (SECT // 4) - len(fat))
    fat_bytes = struct.pack(f"<{len(fat)}I", *fat)
    for k in range(nfat):
        sectors.append(fat_bytes[k * SECT:(k + 1) * SECT])
    difat = [fat_start + k for k in range(nfat)] + [FREE] * (109 - nfat)
    header = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<IIIIIIIII", 0, nfat, dir_start, 0, 4096, ENDOFCHAIN, 0, ENDOFCHAIN, 0)
              + struct.pack("<109I", *difat))
    with open(path, "wb") as fh:
        fh.write(header + b"".join(sectors))


def msg_tree(subject, sender, sender_addr, body, recipients=(), attachments=()):
    """합성 Outlook .msg 구조. 글자 속성은 유니코드(001F) 스트림, 4096바이트가 되게 끝을 공백으로 채움."""
    def u(s):
        return (s + " " * max(0, 2050 - len(s))).encode("utf-16-le")

    def b(data):
        return data + b"\0" * max(0, 4096 - len(data))
    t = {"__properties_version1.0": b(b""), "__substg1.0_0037001F": u(subject), "__substg1.0_0C1A001F": u(sender),
         "__substg1.0_0C1F001F": u(sender_addr), "__substg1.0_1000001F": u(body)}
    for i, (name, addr) in enumerate(recipients):
        t[f"__recip_version1.0_#{i:08X}"] = {"__substg1.0_3001001F": u(name), "__substg1.0_39FE001F": u(addr),
                                             "__properties_version1.0": b(b"")}
    for i, (fname, data) in enumerate(attachments):
        t[f"__attach_version1.0_#{i:08X}"] = {"__substg1.0_3707001F": u(fname), "__substg1.0_37010102": b(data),
                                              "__properties_version1.0": b(b"")}
    return t
