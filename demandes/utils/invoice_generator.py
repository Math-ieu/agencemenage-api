import os
from io import BytesIO
from dataclasses import dataclass
from typing import List, Optional
from datetime import date
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    HRFlowable, Image as RLImage,
)

from django.conf import settings

# ── Infos agence ─────────────────────────────
AGENCY_INFO = {
    "name":          "AGENCE MENAGE SARL AU",
    "address_line1": "Siège : 96, bd d'Anfa, Rés. Le Printemps d'Anfa, 7e ét., n° 71",
    "address_line2": "Casablanca, Maroc",
    "bureau_casa":   "Accueil : 36, bd d'Anfa, Rés. Anafee A, n° 78, 7e ét., Casablanca",
    "bureau_rabat":  "Avenue Hassan II, centre commercial REDA porte G, appt. 49",
    "email":         "contact@agencemenage.ma",
    "phone":         "06 64 22 67 90 / WhatsApp 06 64 33 14 63",
    "phone2":        "05 22 20 02 39",
    "rc":            "704771",
    "patente":       "35409085",
    "if_":           "71002832",
    "ice":           "003854034000063",
    "rib":           "011 780 0 00036 21 000139 83 89",
    "bank":          "Bank Of Africa",
    "account_holder":"AGENCE MENAGE SARL AU",
}

# ── Couleurs ─────────────────────────────────
TEAL        = colors.HexColor("#00A896")
DARK_GRAY   = colors.HexColor("#333333")
LIGHT_GRAY  = colors.HexColor("#F5F5F5")
BORDER_COLOR= colors.HexColor("#CCCCCC")


# ─────────────────────────────────────────────
#  MODÈLES DE DONNÉES
# ─────────────────────────────────────────────
@dataclass
class InvoiceItem:
    designation: str
    amount: float   # HT

@dataclass
class InvoiceData:
    invoice_number:   str
    invoice_date:     date
    client_name:      str
    client_ice:       str
    client_address:   str
    service_type:     str
    frequency:        str
    items:            List[InvoiceItem]
    montant_service:  Optional[float] = None
    reduction_label:  Optional[str] = None
    reduction_amount: float = 0.0
    tva_active:       bool = True
    tva_rate:         float = 0.20
    logo_path:        Optional[str] = None
    signature_path:   Optional[str] = None

    @property
    def total_brut(self):
        if self.montant_service is not None and self.montant_service > 0:
            return float(self.montant_service)
        return sum(i.amount for i in self.items)

    @property
    def total_ht(self):
        return max(0.0, float(self.total_brut) - float(self.reduction_amount))

    @property
    def tva_amount(self):
        if not self.tva_active or self.tva_rate <= 0:
            return 0.0
        return round(float(self.total_ht) * self.tva_rate, 2)

    @property
    def net_a_payer(self):
        return float(self.total_ht) + self.tva_amount

    @property
    def total_ttc(self):
        return self.net_a_payer

    def get_logo_path(self):      return self.logo_path or os.path.join(settings.BASE_DIR, "assets", "logo.png")
    def get_signature_path(self): return self.signature_path or os.path.join(settings.BASE_DIR, "assets", "signature.png")


# ─────────────────────────────────────────────
#  GÉNÉRATEUR
# ─────────────────────────────────────────────
class InvoiceGenerator:
    PAGE_W, PAGE_H = A4
    MARGIN = 18 * mm

    def __init__(self, data: InvoiceData):
        self.data = data
        self._setup_styles()

    def _setup_styles(self):
        base = getSampleStyleSheet()["Normal"]
        mk = lambda name, **kw: ParagraphStyle(name, parent=base, **kw)

        self.sNormal  = mk("AMn",  fontSize=9,   leading=13, textColor=DARK_GRAY)
        self.sBold    = mk("AMb",  fontSize=9,   leading=13, textColor=DARK_GRAY, fontName="Helvetica-Bold")
        self.sSmall   = mk("AMs",  fontSize=7.5, leading=11, textColor=DARK_GRAY)
        self.sRight   = mk("AMr",  fontSize=9,   leading=13, textColor=DARK_GRAY, alignment=TA_RIGHT)
        self.sBoldR   = mk("AMbr", fontSize=9,   leading=13, textColor=DARK_GRAY, fontName="Helvetica-Bold", alignment=TA_RIGHT)
        self.sFooter  = mk("AMf",  fontSize=7,   leading=10, textColor=colors.HexColor("#555555"), alignment=TA_CENTER)
        self.sAmtR    = mk("AMar", fontSize=9,   leading=13, textColor=DARK_GRAY, alignment=TA_RIGHT)
        self.sHdrC    = mk("AMhc", fontSize=9,   leading=13, textColor=colors.white, fontName="Helvetica-Bold", alignment=TA_CENTER)
        self.sHdrR    = mk("AMhr", fontSize=9,   leading=13, textColor=colors.white, fontName="Helvetica-Bold", alignment=TA_RIGHT)
        self.sTTCl    = mk("AMtl", fontSize=9,   leading=13, textColor=colors.white, fontName="Helvetica-Bold", alignment=TA_RIGHT)
        self.sTTCv    = mk("AMtv", fontSize=11,  leading=14, textColor=TEAL,         fontName="Helvetica-Bold", alignment=TA_RIGHT)

    def _p(self, text, style=None):
        return Paragraph(str(text), style or self.sNormal)

    def _img(self, path, w_mm, max_h_mm):
        if path and os.path.exists(path):
            img = RLImage(path, width=w_mm * mm)
            img.drawHeight = min(img.drawWidth * img.imageHeight / img.imageWidth, max_h_mm * mm)
            return img
        return None

    def _fmt(self, v):
        return f"{float(v):,.2f}".replace(",", " ")

    # ── HEADER ───────────────────────────────
    def _build_header(self) -> Table:
        d = self.data
        col_w = self.PAGE_W - 2 * self.MARGIN
        LEFT_W  = 90 * mm
        RIGHT_W = col_w - LEFT_W

        sAddr = ParagraphStyle("addr", parent=self.sNormal, fontSize=9, leading=13)
        sBoldA= ParagraphStyle("baddr",parent=sAddr, fontName="Helvetica-Bold")

        logo = self._img(d.get_logo_path(), w_mm=40, max_h_mm=22)
        left = []
        if logo:
            left.append(logo)
        else:
            left.append(self._p(f"<b>{AGENCY_INFO['name']}</b>", sBoldA))
        left += [
            Spacer(1, 2*mm),
            self._p(f"<b>{AGENCY_INFO['name']}</b>", sBoldA),
            self._p(AGENCY_INFO["address_line1"], sAddr),
            self._p(AGENCY_INFO["address_line2"], sAddr),
        ]

        sDateLabel = ParagraphStyle("dl", parent=self.sNormal, fontSize=9, fontName="Helvetica-Bold")
        sClientLbl = ParagraphStyle("cl", parent=self.sNormal, fontSize=9, fontName="Helvetica-Bold")
        sClientVal = ParagraphStyle("cv", parent=self.sNormal, fontSize=9, fontName="Helvetica-Bold")
        sClientSub = ParagraphStyle("cs", parent=self.sNormal, fontSize=9)

        date_tbl = Table(
            [[
                self._p("<b>Date de facture :</b>", sDateLabel),
                self._p(d.invoice_date.strftime("%d/%m/%Y"), self.sRight),
            ]],
            colWidths=[RIGHT_W * 0.55, RIGHT_W * 0.45],
            style=TableStyle([
                ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
                ("TOPPADDING",    (0,0), (-1,-1), 0),
                ("BOTTOMPADDING", (0,0), (-1,-1), 0),
                ("LEFTPADDING",   (0,0), (-1,-1), 0),
                ("RIGHTPADDING",  (0,0), (-1,-1), 0),
            ])
        )

        right = [
            date_tbl,
            Spacer(1, 8*mm),
            self._p("<b>Client:</b>",                                          sClientLbl),
            self._p(f"<b>{xml_escape(str(d.client_name or ''))}</b>",          sClientVal),
            self._p(f"ICE: {xml_escape(str(d.client_ice or ''))}",             sClientSub),
            self._p(f"Adresse: {xml_escape(str(d.client_address or ''))}",     sClientSub),
        ]

        tbl = Table(
            [[left, right]],
            colWidths=[LEFT_W, RIGHT_W],
        )
        tbl.setStyle(TableStyle([
            ("VALIGN", (0,0), (-1,-1), "TOP"),
        ]))
        return tbl

    def _build_invoice_meta(self) -> Table:
        d = self.data
        col_w = self.PAGE_W - 2 * self.MARGIN
        rows = [
            [self._p("<b>Facturation n°</b>", self.sBold), self._p(":"), self._p(xml_escape(str(d.invoice_number or '')))],
            [self._p("<b>Service</b>",        self.sBold), self._p(":"), self._p(xml_escape(str(d.service_type or '')))],
            [self._p("<b>Fréquence</b>",      self.sBold), self._p(":"), self._p(xml_escape(str(d.frequency or '')))],
        ]
        tbl = Table(rows, colWidths=[35*mm, 5*mm, col_w - 40*mm])
        tbl.setStyle(TableStyle([
            ("VALIGN",        (0,0), (-1,-1), "TOP"),
            ("TOPPADDING",    (0,0), (-1,-1), 2),
            ("BOTTOMPADDING", (0,0), (-1,-1), 2),
        ]))
        return tbl

    def _build_items_table(self) -> Table:
        d = self.data
        col_w = self.PAGE_W - 2 * self.MARGIN
        DES_W = col_w * 0.65
        AMT_W = col_w * 0.35

        rows = [[
            self._p("<b>Désignation</b>", self.sHdrC),
            self._p("<b>Montant</b>",     self.sHdrR),
        ]]

        for item in d.items:
            rows.append([
                self._p(xml_escape(str(item.designation or ''))),
                self._p(f"{self._fmt(item.amount)} MAD", self.sAmtR),
            ])

        rows.append([Spacer(1, 4*mm), ""])

        # Montant du service
        rows.append([
            self._p("Montant du service :", ParagraphStyle("ms", parent=self.sNormal, alignment=TA_RIGHT, fontName="Helvetica-Bold")),
            self._p(f"{self._fmt(d.total_brut)} MAD", self.sAmtR),
        ])

        # Réduction appliquée si présente
        if d.reduction_amount > 0:
            reduc_text = "Réduction appliquée :"
            if d.reduction_label:
                reduc_text = f"Réduction appliquée ({xml_escape(str(d.reduction_label))}) :"
            rows.append([
                self._p(reduc_text, ParagraphStyle("mred", parent=self.sNormal, alignment=TA_RIGHT, textColor=colors.HexColor("#c53030"))),
                self._p(f"− {self._fmt(d.reduction_amount)} MAD", ParagraphStyle("mredv", parent=self.sNormal, alignment=TA_RIGHT, textColor=colors.HexColor("#c53030"))),
            ])

        # Total HT (affiché si réduction ou si TVA active)
        if d.reduction_amount > 0 or (d.tva_active and d.tva_rate > 0):
            rows.append([
                self._p("Total HT :", ParagraphStyle("tht", parent=self.sNormal, alignment=TA_RIGHT)),
                self._p(f"{self._fmt(d.total_ht)} MAD", self.sAmtR),
            ])

        # TVA (uniquement si l'option TVA est activée)
        if d.tva_active and d.tva_rate > 0:
            rows.append([
                self._p(f"TVA {int(round(d.tva_rate*100))}% :", ParagraphStyle("ttva", parent=self.sNormal, alignment=TA_RIGHT)),
                self._p(f"{self._fmt(d.tva_amount)} MAD", self.sAmtR),
            ])

        # Net à payer
        net_label = "NET À PAYER (T.T.C) :" if (d.tva_active and d.tva_rate > 0) else "NET À PAYER :"
        rows.append([
            self._p(net_label, self.sTTCl),
            self._p(f"<b>{self._fmt(d.net_a_payer)} MAD</b>", self.sTTCv),
        ])

        n        = len(rows)
        item_end = len(d.items)
        ttc_row  = n - 1

        tbl = Table(rows, colWidths=[DES_W, AMT_W])
        tbl.setStyle(TableStyle([
            ("BACKGROUND",    (0,0),         (-1,0),        TEAL),
            ("ROWBACKGROUND", (0,1),         (-1,item_end), [colors.white, LIGHT_GRAY]),
            ("BACKGROUND",    (0,ttc_row),   (-1,ttc_row),  DARK_GRAY),
            ("BOX",           (0,0),         (-1,ttc_row-1),0.5, BORDER_COLOR),
            ("LINEABOVE",     (0,ttc_row),   (-1,ttc_row),  1,   DARK_GRAY),
            ("TOPPADDING",    (0,0), (-1,-1), 5),
            ("BOTTOMPADDING", (0,0), (-1,-1), 5),
            ("LEFTPADDING",   (0,0), (-1,-1), 6),
            ("RIGHTPADDING",  (0,0), (-1,-1), 6),
            ("VALIGN",        (0,0), (-1,-1), "MIDDLE"),
        ]))
        return tbl

    def _build_payment_block(self) -> Table:
        info = AGENCY_INFO
        left = [
            self._p("<u><b>Règlement par virement</b></u>", self.sBold),
            Spacer(1, 2*mm),
            self._p(f"<b>RIB :</b>  {info['rib']}"),
            self._p(f"<b>Banque :</b>  {info['bank']}"),
            self._p(f"<b>Titulaire du compte :</b>  {info['account_holder']}"),
            self._p(f"<b>Téléphone :</b>  {info['phone2']}"),
            Spacer(1, 2*mm),
            self._p("<i>Merci d'envoyer le justificatif de virement par WhatsApp</i>", self.sSmall),
        ]
        sig = self._img(self.data.get_signature_path(), w_mm=32, max_h_mm=22)
        right = [sig] if sig else [self._p("")]

        col_w = self.PAGE_W - 2 * self.MARGIN
        tbl = Table([[left, right]], colWidths=[col_w * 0.65, col_w * 0.35])
        tbl.setStyle(TableStyle([
            ("VALIGN", (0,0), (-1,-1), "BOTTOM"),
            ("ALIGN",  (1,0), (1,0),   "CENTER"),
        ]))
        return tbl

    def _build_footer(self) -> Paragraph:
        info = AGENCY_INFO
        return self._p(
            f"<b>{info['name']} SARL</b> – Entreprise de ménage pour entreprises et particuliers<br/>"
            f"Bureau Casa : {info['bureau_casa']} / Bureau Rabat : {info['bureau_rabat']} – "
            f"Email : {info['email']}, téléphone : {info['phone']}<br/>"
            f"RC : {info['rc']} – Patente : {info['patente']} – IF : {info['if_']} – ICE : {info['ice']}",
            self.sFooter
        )

    def generate(self, output: BytesIO) -> BytesIO:
        doc = SimpleDocTemplate(
            output, pagesize=A4,
            leftMargin=self.MARGIN, rightMargin=self.MARGIN,
            topMargin=self.MARGIN, bottomMargin=self.MARGIN,
            title=f"Facture {self.data.invoice_number}",
        )
        story = [
            self._build_header(),
            Spacer(1, 8*mm),
            HRFlowable(width="100%", thickness=0.5, color=BORDER_COLOR),
            Spacer(1, 4*mm),
            self._build_invoice_meta(),
            Spacer(1, 6*mm),
            self._build_items_table(),
            Spacer(1, 8*mm),
            self._build_payment_block(),
            Spacer(1, 10*mm),
            HRFlowable(width="100%", thickness=4, color=TEAL),
            Spacer(1, 3*mm),
            self._build_footer(),
        ]
        doc.build(story)
        output.seek(0)
        return output


def generate_invoice(data: InvoiceData, output: Optional[BytesIO] = None) -> BytesIO:
    buf = output or BytesIO()
    return InvoiceGenerator(data).generate(buf)
