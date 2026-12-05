"""Print docs/effects.md from the effect metadata: python docs/gen_effects.py > docs/effects.md"""

import sys; sys.path.insert(0, __import__('os').path.join(__import__('os').path.dirname(__file__), '..'))
from droplight.effects import EFFECTS
G={"drop":("Drop","Drop"),"calm":("Calm","Spokojnie"),"buildup":("Build-up","Rozkręcanie")}
CH={"bass":"bass","hihat":"hi-hat","vocal":"vocal"}
CHPL={"bass":"bas","hihat":"talerze","vocal":"wokal"}
out=[]
out.append("# Effects / Efekty\n")
out.append("All %d looks DropLight can play, generated from `droplight/effects.py`. Every look uses only the layout geometry, so it works on a strip, a TV frame and on groups of lamps. You can switch each one off in the **Effects** tab of the panel (or `POST /api/effects/{id}`).\n" % len(EFFECTS))
out.append("Wszystkie efekty DropLight (z `droplight/effects.py`). Każdy działa na taśmie, ramce i grupach lamp; każdy można wyłączyć w zakładce **Efekty** panelu.\n")
out.append("- **Group / grupa** — the song part the look is used in: *Drop* (also groove), *Calm* (calm parts and pauses), *Build-up* (the bars before a drop).")
out.append("- **Character / charakter** — the sound the look fits best. When the music is dominated by bass, hi-hats or vocals, matching looks are picked more often (bass = bas, hi-hat = talerze, vocal = wokal).\n")
for g in ("drop","calm","buildup"):
    items=[e for e in EFFECTS.values() if e.group==g]
    out.append(f"## {G[g][0]} / {G[g][1]} ({len(items)})\n")
    out.append("| id | English | Polski | Character / charakter | Description | Opis |")
    out.append("|---|---|---|---|---|---|")
    for e in items:
        ch=", ".join(f"{CH[c]} / {CHPL[c]}" for c in e.character) or "—"
        out.append(f"| `{e.id}` | {e.name['en']} | {e.name['pl']} | {ch} | {e.description['en']} | {e.description['pl']} |")
    out.append("")
out.append("_Regenerate this table after changing effects:_ `python docs/gen_effects.py > docs/effects.md`\n")
print("\n".join(out))
