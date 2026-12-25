"""Draw the six fictional storyboards in memory for a source-only installation.

No file reads or writes. The browser rasterizes this self-contained SVG.
"""
from functools import lru_cache
import random


@lru_cache(maxsize=6)
def storyboard(number: int) -> bytes:
    if type(number) is not int or number not in range(1, 7):
        raise ValueError("未找到演示镜头")
    sky, light, sea, sun, tower = [
        ("375660", "ffaf74", "739497", 1050, 690),
        ("41647a", "f9d4a5", "90b6ba", 691, 1192),
        ("425f76", "ffc591", "739ca5", 570, 434),
        ("263c4b", "fec691", "bc9585", 1190, 0),
        ("213949", "ee9478", "807482", 975, 0),
        ("537599", "ffdeac", "94b1b6", 390, 1144),
    ][number - 1]
    r = random.Random(182 + number)
    parts = [f"""<svg xmlns="http://www.w3.org/2000/svg" width="1344" height="608" viewBox="0 0 1680 760">
    <defs>
      <linearGradient id="sky" x2="0" y2="1"><stop stop-color="#{sky}"/><stop offset="1" stop-color="#{light}"/></linearGradient>
      <linearGradient id="water" x2="0" y2="1"><stop stop-color="#{sea}"/><stop offset="1" stop-color="#122f40"/></linearGradient>
      <radialGradient id="sun"><stop stop-color="#fffbd1"/><stop offset=".27" stop-color="#ffcf87" stop-opacity=".85"/><stop offset="1" stop-color="#ffbc73" stop-opacity="0"/></radialGradient>
      <radialGradient id="edge" r=".72"><stop offset=".60" stop-color="#131523" stop-opacity="0"/><stop offset="1" stop-color="#131523" stop-opacity=".35"/></radialGradient>
    </defs><path fill="url(#sky)" d="M0 0H1680V470H0Z"/>
    <ellipse cx="{sun}" cy="353" rx="587" ry="362" fill="url(#sun)"/>"""]
    add = parts.append

    def ridge(x0, x1, points, base, fill, opacity=1, scale=10):
        path = [f"M{x0} {base}"]
        n = len(points) - 1
        for x in range(x0, x1, 5):
            q = (x - x0) * n / (x1 - x0)
            k = int(q)
            y = points[k] + (points[k + 1] - points[k]) * (q - k)
            path.append(f"L{x} {round(y + r.uniform(-scale, scale))}")
        add(f'<path d="{"".join(path)}L{x1} {base}Z" fill="#{fill}" opacity="{opacity}"/>')

    # Long, irregular cloud bands.
    for i in range(40):
        x, y = r.randrange(-250, 1520), r.randrange(-40, 285)
        length, h = r.randrange(140, 740), r.randrange(6, 46)
        ink = light if i % 3 else sky
        band = [y + r.randint(-h // 2, h // 2) for _ in range(12)]
        ridge(x, x + length, [band[0] + h, *band, band[-1] + h], y + h, ink, ".075", 3)
    add(f'<circle fill="#fff7d7" cx="{sun}" cy="353" r="28"/>')
    ridge(0, 1680, [325, 344, 305, 395, 381, 418, 425, 360, 333, 305, 312, 260, 300], 465, "586477", ".32")
    ridge(0, 920, [356, 348, 408, 401, 427, 432, 454, 465], 465, "2c4d60", ".41")
    ridge(744, 1680, [460, 453, 418, 399, 405, 369, 393, 325, 344], 465, "2b485b", ".46")
    add('<path fill="url(#water)" d="M0 465H1680V760H0Z"/>')
    for i in range(6):
        strokes = []
        for _ in range(180):
            y = r.randrange(466, 760)
            x = r.randrange(-40, 1680) if i < 4 else round(r.gauss(sun - 18, 45 + (y - 465) * .16))
            strokes.append(f"M{x} {y}h{r.randint(5, 42)}")
        ink = ["#ffdfb0", "#264753", "#aed4ce", "#102e37", "#ffc27f", "#ffdda1"][i]
        alpha = [.11, .27, .16, .19, .36, .26][i]
        add(f'<path d="{"".join(strokes)}" stroke="{ink}" stroke-opacity="{alpha}" stroke-width="{i % 3 + 1}"/>')

    if tower:
        size = {1: 1.16, 3: .93}.get(number, .69)
        add(f'<g transform="translate({tower} 505) scale({size})">')
        ridge(-280, 232, [0, -12, -20, -44, -56, -58, -62, -67, -51, -36, -14, -19, -2], 3, "213b45", 1, 6)
        add("""<path d="M-28 -62L-15 -239H16L28 -62Z" fill="#fcdaab"/>
          <path d="M-5 -62L3 -239H16L28 -62Z" fill="#51636a"/>
          <path d="M-19 -180L-17 -210H18L20 -180Z" fill="#ac4d36"/>
          <path d="M-8 -173v12m0 27v12m0 27v12" stroke="#273640" stroke-width="6"/>
          <path d="M-17 -275h34v36h-34Z" fill="#ffdc97"/>
          <path d="M-18 -276v38m10 -38v38m16 -38v38m10 -38v38M0 -321v30M-32 -238v-19h64v19" stroke="#23333a" stroke-width="3" fill="none"/>
          <path d="M-27 -239h54v7h-54ZM-27 -282L0 -305L27 -282v7h-54Z" fill="#23333a"/>
          <path d="M0 -261L-1780 -115V-322Z" fill="#ffe8ae" opacity=".14"/>
          <circle cy="-261" r="61" fill="url(#sun)" opacity=".6"/><circle cy="-261" r="9" fill="#ffffdc"/>""")
        for x in (-95, 31, 85):
            add(f"""<g transform="translate({x} -89)"><path fill="#c9aa86" d="M0 0h49v36H0Z"/>
              <path fill="#293643" d="M0 0L24 -22L49 0ZM26 0h23v36H26Z"/><path fill="#ffda88" d="M9 10h9v10H9Z"/></g>""")
        add('</g>')
    boat = "translate(690 563) scale(2)" if number == 5 else "translate(865 478) scale(.36)"
    add(f"""<g transform="{boat}"><path d="M-100 -20H96L73 0H-86ZM-26 -41v-11h39v11Z" fill="#192c35"/>
        <path d="M-62 -41H45v21H-62Z" fill="#bea988"/><path d="M-15 -81v33" stroke="#142b37" stroke-width="3"/>
        <path d="M-58 -32H43" stroke="#ffe4a1" stroke-width="7" stroke-dasharray="6 6"/></g>""")
    for _ in range(6):
        x, y, n = r.randrange(665, 960), r.randrange(146, 259), r.randint(8, 19)
        add(f'<path d="M{x} {y}q{n} 0 {n} 6q4 -6 {n} -6" fill="none" stroke="#23343f" stroke-width="2"/>')
    if number in (2, 3):
        for x in range(48, 1690, 278):
            add(f'<path d="M{x} {565 + x // 58}v212" stroke="#132a33" stroke-width="14"/>')
        for y, width in ((569, 15), (669, 6)):
            add(f'<path d="M0 {y}l1680 29" stroke="#102731" stroke-width="{width}"/>')
            add(f'<path d="M0 {y-width//2}l1680 29" stroke="#dfa478" stroke-width="3"/>')
        pose = "translate(1188 302) scale(1.15)" if number == 3 else "translate(938 378) scale(.74)"
        add(f"""<g transform="{pose}">
          <path fill="#18222b" d="M-36 270L-22 575H15L2 283L20 562H56L49 270Z"/>
          <path fill="#ae3629" d="M-28 61L-74 82Q-93 105 -90 196L-74 212L-61 202Q-85 334 -110 367L-25 393L110 368L152 339Q64 194 68 97L21 66Z"/>
          <path fill="#e95632" d="M-67 93Q-96 138 -85 210L-69 185L-52 117Z"/>
          <path fill="#5e2326" d="M55 90L68 97Q82 218 153 340L111 369L60 270L43 188Z"/>
          <path fill="#8e2823" d="M-40 122L-70 300L-102 354L-50 329L-12 224ZM14 110L11 257L44 379L113 367L50 237Z"/>
          <path fill="#cf422a" d="M-61 85L-42 53L17 50L59 79L46 105L16 124L-45 104Z"/>
          <path fill="#1b232a" d="M-42 24C-55 -28 13 -57 31 -3Q34 43 60 66L-22 69Z"/>
          <path d="M-46 15Q-43 -29 -6 -31M-82 112L-71 86L-47 75" stroke="#ffbc76" stroke-width="3" fill="none"/>""")
        for _ in range(72):
            x, y = r.randrange(67, 142), r.randrange(19, 83)
            add(f'<path d="M1 {r.randrange(-12,39)}Q51 {y+30} {x} {y}" stroke="#1d1f27" fill="none" stroke-width="{r.randint(1,4)}" opacity=".5"/>')
        add("""<path d="M48 80L-52 203" stroke="#33262a" stroke-width="10"/>
          <path d="M-91 190L-30 198L-41 260L-96 244Z" fill="#382727"/></g>""")
    elif number == 4:
        add("""<path fill="#edc59a" d="M429 286L1107 164L1194 531L512 650Z"/>
          <path fill="#f8dfb4" d="M429 286L838 447L1107 164Z"/><circle cx="830" cy="423" r="46" fill="#972d20"/>
          <path d="M0 600L569 385L583 420L538 499L624 569L401 760H0Z" fill="#763f38"/>
          <path d="M1680 669L1188 341L1163 362L1079 354L1023 373L1098 428L1123 542L1388 760H1680Z" fill="#a46345"/>
          <path d="M0 575L351 444L461 760H0ZM1680 450L1346 417L1246 760H1680Z" fill="#92291f"/>""")
    else:
        ridge(0, 410, [536, 610, 630, 652, 704, 709, 762], 760, "102633")
        ridge(1140, 1680, [760, 690, 689, 661, 642, 543, 567, 497], 760, "102633")
    add('<path fill="url(#edge)" d="M0 0H1680V760H0Z"/></svg>')
    return "".join(parts).encode("utf-8")
