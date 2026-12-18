# Generated for V6 RC4 Final — C23 / A13 :
# 1. Enlever la mention HT ajoutée par erreur côté Hôtes dans le guide Airbnb
# 2. Conserver explicitement HT côté Conciergeries / professionnels
# 3. Ajouter la grille tarifaire Marrakech A13 si absente
import re
from django.db import migrations


MARRAKECH_A13_MARKDOWN_SECTION = """
### Tarifs ménage Airbnb à Marrakech (grille A13)

| Typologie | Hôte (1 à 2 biens) | Conciergerie (3 biens et +) |
|---|---|---|
| Studio / 1 chambre | 230 DH | 180 DH HT |
| 2 chambres | 260 DH | 210 DH HT |
| 3 chambres | 290 DH | 240 DH HT |
| 4 chambres | 320 DH | 270 DH HT |
| 5 chambres | 350 DH | 300 DH HT |
| Villa / Riad (2 intervenantes) | 500 DH | 400 DH HT |

*À Marrakech, 50 DH par intervenante et par passage sont inclus dans la grille ci-dessus (soit +100 DH inclus pour les villas et riads avec 2 intervenantes). Service linge et packs réassort non disponibles à Marrakech. Les tarifs conciergeries sont exprimés en DH HT.*
""".strip()

MARRAKECH_A13_HTML_SECTION = """
<h3>Tarifs ménage Airbnb à Marrakech (grille A13)</h3>
<table>
  <thead>
    <tr><th>Typologie</th><th>Hôte (1 à 2 biens)</th><th>Conciergerie (3 biens et +)</th></tr>
  </thead>
  <tbody>
    <tr><td>Studio / 1 chambre</td><td>230 DH</td><td>180 DH HT</td></tr>
    <tr><td>2 chambres</td><td>260 DH</td><td>210 DH HT</td></tr>
    <tr><td>3 chambres</td><td>290 DH</td><td>240 DH HT</td></tr>
    <tr><td>4 chambres</td><td>320 DH</td><td>270 DH HT</td></tr>
    <tr><td>5 chambres</td><td>350 DH</td><td>300 DH HT</td></tr>
    <tr><td>Villa / Riad (2 intervenantes)</td><td>500 DH</td><td>400 DH HT</td></tr>
  </tbody>
</table>
<p><em>À Marrakech, 50 DH par intervenante et par passage sont inclus dans la grille ci-dessus (soit +100 DH inclus pour les villas et riads avec 2 intervenantes). Service linge et packs réassort non disponibles à Marrakech. Les tarifs conciergeries sont exprimés en DH HT.</em></p>
""".strip()

DH_WITHOUT_TAX_RE = re.compile(r"(\b\d[\d\s\u00a0]*\s*DH)\b(?!\s*(?:HT|TTC)\b)", re.IGNORECASE)
DH_WITH_HT_RE = re.compile(r"(\b\d[\d\s\u00a0]*\s*DH)\s+HT\b", re.IGNORECASE)


def _strip_ht(text: str) -> str:
    return DH_WITH_HT_RE.sub(r"\1", text)


def _ensure_ht(text: str) -> str:
    return DH_WITHOUT_TAX_RE.sub(r"\1 HT", text)


def _fix_html_tables(content: str) -> str:
    """Corrige colonne par colonne les tableaux HTML Hôte (sans HT) / Conciergerie (avec HT)."""
    def process_table(match):
        table_html = match.group(0)
        low = table_html.lower()
        if "conciergerie" not in low and "hôte" not in low and "hote" not in low:
            return table_html

        header_cells = re.findall(r"<th\b[^>]*>(.*?)</th>", table_html, flags=re.IGNORECASE | re.DOTALL)
        host_cols = set()
        concierge_cols = set()
        for idx, h in enumerate(header_cells):
            h_clean = re.sub(r"<[^>]+>", "", h).lower()
            if "hôte" in h_clean or "hote" in h_clean or "particulier" in h_clean:
                host_cols.add(idx)
            elif "conciergerie" in h_clean or "pro" in h_clean or "b2b" in h_clean:
                concierge_cols.add(idx)

        if not host_cols and not concierge_cols:
            return table_html

        def process_row(row_match):
            row_html = row_match.group(0)
            if "<th" in row_html.lower() and "<td" not in row_html.lower():
                return row_html
            col_idx = 0

            def process_cell(cell_match):
                nonlocal col_idx
                open_tag, body, close_tag = cell_match.groups()
                idx = col_idx
                col_idx += 1
                if idx in host_cols:
                    body = _strip_ht(body)
                elif idx in concierge_cols:
                    body = _ensure_ht(body)
                return f"{open_tag}{body}{close_tag}"

            return re.sub(
                r"(<t[dh]\b[^>]*>)(.*?)(</t[dh]>)",
                process_cell,
                row_html,
                flags=re.IGNORECASE | re.DOTALL,
            )

        return re.sub(r"<tr\b[^>]*>.*?</tr>", process_row, table_html, flags=re.IGNORECASE | re.DOTALL)

    return re.sub(r"<table\b[^>]*>.*?</table>", process_table, content, flags=re.IGNORECASE | re.DOTALL)


def fix_airbnb_guide_content(content: str, slug: str = "") -> str:
    """
    C23 / A13 :
    - Supprime `HT` côté hôtes / particuliers dans les tableaux Markdown et HTML ainsi que dans les sections Hôtes
    - Conserve / applique `HT` côté conciergeries / professionnels
    - Ajoute la grille Marrakech A13 complète si absente d'un guide tarifaire Airbnb
    """
    if not content:
        return content

    updated = _fix_html_tables(content)

    lines = updated.splitlines()
    out_lines = []
    md_host_cols: set[int] = set()
    md_concierge_cols: set[int] = set()
    in_md_table = False
    section_role: str | None = None  # 'host' | 'concierge' | None

    for line in lines:
        stripped = line.strip()
        low = stripped.lower()

        is_heading = (
            stripped.startswith("#")
            or bool(re.match(r"^<h[1-6]\b", low))
            or (stripped.startswith("**") and stripped.endswith("**") and len(stripped) < 120)
        )
        if is_heading:
            in_md_table = False
            md_host_cols.clear()
            md_concierge_cols.clear()
            has_host = any(k in low for k in ("hôte", "hote", "particulier"))
            has_conc = any(k in low for k in ("conciergerie", "professionnel", "b2b"))
            if has_host and not has_conc:
                section_role = "host"
            elif has_conc and not has_host:
                section_role = "concierge"
            else:
                section_role = None
            out_lines.append(line)
            continue

        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 3:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if not in_md_table:
                in_md_table = True
                md_host_cols = {
                    idx for idx, c in enumerate(cells)
                    if any(k in c.lower() for k in ("hôte", "hote", "particulier"))
                }
                md_concierge_cols = {
                    idx for idx, c in enumerate(cells)
                    if any(k in c.lower() for k in ("conciergerie", "pro", "b2b"))
                }
                out_lines.append(line)
                continue

            if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c):
                out_lines.append(line)
                continue

            if md_host_cols or md_concierge_cols:
                new_cells = []
                for idx, cell in enumerate(cells):
                    if idx in md_host_cols:
                        new_cells.append(_strip_ht(cell))
                    elif idx in md_concierge_cols:
                        new_cells.append(_ensure_ht(cell))
                    else:
                        new_cells.append(cell)
                out_lines.append("| " + " | ".join(new_cells) + " |")
                continue
        else:
            in_md_table = False
            md_host_cols.clear()
            md_concierge_cols.clear()

        # Hors tableau : corriger les lignes explicitement Hôte vs Conciergerie
        # (ne jamais ajouter HT aux mentions générales de transport 50 DH/intervenante/passage)
        has_host_kw = any(k in low for k in ("hôte", "hote", "particulier"))
        has_conc_kw = any(k in low for k in ("conciergerie", "professionnel", "b2b"))
        is_transport_note = "par intervenante" in low or "villa" in low and "+100" in low
        if (section_role == "host" or (has_host_kw and not has_conc_kw)) and "dh ht" in low:
            line = _strip_ht(line)
        elif not is_transport_note and (section_role == "concierge" or (has_conc_kw and not has_host_kw)):
            line = _ensure_ht(line)

        out_lines.append(line)

    result = "\n".join(out_lines)
    if content.endswith("\n") and not result.endswith("\n"):
        result += "\n"

    # Ajouter la grille Marrakech A13 dans le guide tarifaire Airbnb si absente
    low_res = result.lower()
    is_tariff_guide = (
        "tarif" in (slug or "").lower()
        or ("180 dh" in low_res and "130 dh" in low_res)
        or ("conciergerie" in low_res and "studio" in low_res)
    )
    has_marrakech_a13 = (
        "marrakech" in low_res
        and "230 dh" in low_res
        and "500 dh" in low_res
        and "400 dh ht" in low_res
    )
    if is_tariff_guide and not has_marrakech_a13:
        is_html = bool(re.search(r"<(p|h[1-6]|table|div)\b", result, flags=re.IGNORECASE))
        block = MARRAKECH_A13_HTML_SECTION if is_html else MARRAKECH_A13_MARKDOWN_SECTION
        result = result.rstrip() + "\n\n" + block + "\n"

    return result


def apply_c23_fix_to_airbnb_posts(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    candidates = Post.objects.filter(slug__icontains="airbnb") | Post.objects.filter(
        title__icontains="airbnb"
    )
    for post in candidates.distinct():
        original = post.content or ""
        updated = fix_airbnb_guide_content(original, slug=post.slug or "")
        if updated != original:
            post.content = updated
            post.save(update_fields=["content"])


class Migration(migrations.Migration):

    dependencies = [
        ("blog", "0006_add_ht_mention_airbnb_conciergerie_rc4"),
    ]

    operations = [
        migrations.RunPython(apply_c23_fix_to_airbnb_posts, migrations.RunPython.noop),
    ]
