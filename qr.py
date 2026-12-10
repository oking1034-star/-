"""Pure-Python ISO/IEC 18004 QR Code SVG generator (Byte mode, ECC Level L, Versions 1-6)."""

# GF(256) with primitive polynomial 0x11D (x^8 + x^4 + x^3 + x^2 + 1)
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_gen_poly(deg: int) -> list[int]:
    poly = [1]
    for i in range(deg):
        next_poly = [0] * (len(poly) + 1)
        root = _EXP[i]
        for j, coeff in enumerate(poly):
            next_poly[j] ^= coeff
            next_poly[j + 1] ^= _gf_mul(coeff, root)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    buf = data + [0] * ec_len
    for i in range(len(data)):
        factor = buf[i]
        if factor != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], factor)
    return buf[len(data) :]


# Version specs for ECC Level L: (version, data_codewords, ec_per_block, blocks_group1, data_per_g1, blocks_group2, data_per_g2, alignment_centers)
_VERSION_SPECS = [
    (1, 19, 7, 1, 19, 0, 0, []),
    (2, 34, 10, 1, 34, 0, 0, [6, 18]),
    (3, 55, 15, 1, 55, 0, 0, [6, 22]),
    (4, 80, 20, 1, 80, 0, 0, [6, 26]),
    (5, 108, 26, 1, 108, 0, 0, [6, 30]),
    (6, 136, 18, 2, 68, 0, 0, [6, 34]),
]

# Precomputed 15-bit format strings for ECC Level L (bits 01) + masks 0..7 with BCH(15,5) + mask 0x5412
_FORMAT_BITS_L = [
    0x77C4,  # mask 0
    0x72F3,  # mask 1
    0x7DAA,  # mask 2
    0x789D,  # mask 3
    0x662F,  # mask 4
    0x6318,  # mask 5
    0x6C41,  # mask 6
    0x6976,  # mask 7
]


def _encode_bytes(text: str) -> tuple[int, list[int], list[int]]:
    raw = text.encode("utf-8")
    # Byte mode uses 4-bit mode (0100) + 8-bit length (for versions 1..9) + data + 4-bit terminator
    needed_bits = 4 + 8 + len(raw) * 8
    spec = None
    for s in _VERSION_SPECS:
        if needed_bits <= s[1] * 8:
            spec = s
            break
    if spec is None:
        raise ValueError("Text too long for QR versions 1-6")

    version, total_data_cw, ec_cw, g1_blocks, g1_len, g2_blocks, g2_len, align = spec

    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)

    # Terminator up to 4 zeros
    term = min(4, total_data_cw * 8 - len(bits))
    bits.extend([0] * term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cws = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        data_cws.append(val)

    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(data_cws) < total_data_cw:
        data_cws.append(pad_bytes[idx % 2])
        idx += 1

    # Split into blocks and compute ECC
    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    pos = 0
    for _ in range(g1_blocks):
        blk = data_cws[pos : pos + g1_len]
        pos += g1_len
        blocks_data.append(blk)
        blocks_ec.append(_rs_remainder(blk, ec_cw))
    for _ in range(g2_blocks):
        blk = data_cws[pos : pos + g2_len]
        pos += g2_len
        blocks_data.append(blk)
        blocks_ec.append(_rs_remainder(blk, ec_cw))

    interleaved: list[int] = []
    max_d = max(len(b) for b in blocks_data)
    for i in range(max_d):
        for b in blocks_data:
            if i < len(b):
                interleaved.append(b[i])
    for i in range(ec_cw):
        for e in blocks_ec:
            interleaved.append(e[i])

    out_bits: list[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            out_bits.append((cw >> shift) & 1)
    # Remainder bits for versions 2-6 is 7 bits
    if version >= 2:
        out_bits.extend([0] * 7)

    return version, align, out_bits


def _build_matrix(version: int, align: list[int], data_bits: list[int]) -> list[list[int]]:
    size = 17 + 4 * version
    grid = [[-1] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(r: int, c: int, val: int) -> None:
        grid[r][c] = val
        is_func[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        on = (
                            dr in (0, 6)
                            or dc in (0, 6)
                            or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                        set_func(r, c, 1 if on else 0)
                    else:
                        set_func(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    if align:
        for r0 in align:
            for c0 in align:
                if (r0 == 6 and c0 == 6) or (r0 == 6 and c0 == size - 7) or (r0 == size - 7 and c0 == 6):
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        on = abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)
                        set_func(r0 + dr, c0 + dc, 1 if on else 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not is_func[6][i]:
            set_func(6, i, val)
        if not is_func[i][6]:
            set_func(i, 6, val)

    # Dark module
    set_func(4 * version + 9, 8, 1)

    # Reserve format info cells
    for i in range(9):
        if not is_func[8][i]:
            set_func(8, i, 0)
        if not is_func[i][8]:
            set_func(i, 8, 0)
    for i in range(8):
        set_func(8, size - 1 - i, 0)
        if i < 7:
            set_func(size - 1 - i, 8, 0)

    # Place data bits
    bit_idx = 0
    upward = True
    c = size - 1
    while c > 0:
        if c == 6:
            c -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                col = c + dc
                if not is_func[r][col]:
                    bit = data_bits[bit_idx] if bit_idx < len(data_bits) else 0
                    grid[r][col] = bit
                    bit_idx += 1
        upward = not upward
        c -= 2

    # Evaluate 8 masks
    def mask_cond(m: int, r: int, col: int) -> bool:
        if m == 0:
            return (r + col) % 2 == 0
        if m == 1:
            return r % 2 == 0
        if m == 2:
            return col % 3 == 0
        if m == 3:
            return (r + col) % 3 == 0
        if m == 4:
            return (r // 2 + col // 3) % 2 == 0
        if m == 5:
            return ((r * col) % 2 + (r * col) % 3) == 0
        if m == 6:
            return ((r * col) % 2 + (r * col) % 3) % 2 == 0
        return ((r + col) % 2 + (r * col) % 3) % 2 == 0

    def apply_mask_and_format(m: int) -> list[list[int]]:
        mat = [row[:] for row in grid]
        for r in range(size):
            for col in range(size):
                if not is_func[r][col] and mask_cond(m, r, col):
                    mat[r][col] ^= 1
        fmt = _FORMAT_BITS_L[m]
        for i in range(6):
            bit = (fmt >> i) & 1
            mat[8][i] = bit
            mat[size - 1 - i][8] = bit
        mat[8][7] = (fmt >> 6) & 1
        mat[size - 7][8] = (fmt >> 6) & 1
        mat[8][8] = (fmt >> 7) & 1
        mat[8][size - 8] = (fmt >> 7) & 1
        mat[7][8] = (fmt >> 8) & 1
        mat[8][size - 7] = (fmt >> 8) & 1
        for i in range(9, 15):
            bit = (fmt >> i) & 1
            mat[14 - i][8] = bit
            mat[8][size - 15 + i] = bit
        return mat

    def penalty(mat: list[list[int]]) -> int:
        score = 0
        # Rule 1
        for r in range(size):
            run_c = mat[r][0]
            run_len = 1
            for col in range(1, size):
                if mat[r][col] == run_c:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_c = mat[r][col]
                    run_len = 1
            if run_len >= 5:
                score += 3 + (run_len - 5)
        for col in range(size):
            run_c = mat[0][col]
            run_len = 1
            for r in range(1, size):
                if mat[r][col] == run_c:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_c = mat[r][col]
                    run_len = 1
            if run_len >= 5:
                score += 3 + (run_len - 5)
        # Rule 2
        for r in range(size - 1):
            for col in range(size - 1):
                v = mat[r][col]
                if mat[r][col + 1] == v and mat[r + 1][col] == v and mat[r + 1][col + 1] == v:
                    score += 3
        # Rule 3
        pat1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
        pat2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
        for r in range(size):
            for col in range(size - 10):
                seg = mat[r][col : col + 11]
                if seg == pat1 or seg == pat2:
                    score += 40
        for col in range(size):
            for r in range(size - 10):
                seg = [mat[r + k][col] for k in range(11)]
                if seg == pat1 or seg == pat2:
                    score += 40
        # Rule 4
        dark = sum(sum(row) for row in mat)
        pct = (dark * 100) // (size * size)
        prev5 = abs(pct - (pct % 5) - 50) // 5
        next5 = abs(pct + (5 - pct % 5) - 50) // 5
        score += min(prev5, next5) * 10
        return score

    best_mat = None
    best_score = 10**9
    for m in range(8):
        cand = apply_mask_and_format(m)
        s = penalty(cand)
        if s < best_score:
            best_score = s
            best_mat = cand
    assert best_mat is not None
    return best_mat


def render_qr_svg(text: str, box_size: int = 8, quiet: int = 3) -> str:
    version, align, bits = _encode_bytes(text)
    mat = _build_matrix(version, align, bits)
    n = len(mat)
    total = (n + 2 * quiet) * box_size
    rects = []
    for r in range(n):
        for c in range(n):
            if mat[r][c] == 1:
                x = (c + quiet) * box_size
                y = (r + quiet) * box_size
                rects.append(f'<rect x="{x}" y="{y}" width="{box_size}" height="{box_size}"/>')
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#111827">{body}</g></svg>'
    )
