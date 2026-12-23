#!/usr/bin/env python3
"""CEnT-S@Home başvuru takibi.

CISIA'nın herkese açık takvimini dakikada bir okur; evden sınav (CENT@HOME)
için yer açılınca ntfy uygulaması üzerinden telefona bildirim gönderir.
Ek paket gerekmez. Python 3.8 veya üstü yeterlidir.

  python cents_takip.py          takibi başlatır
  python cents_takip.py --test   telefona deneme bildirimi gönderir
  python cents_takip.py --bir    tek kontrol yapar (GitHub Actions için;
                                 konu CENTS_KONU değişkeninden okunur)
"""
import json
import os
import secrets
import sys
import time
import urllib.request
from datetime import datetime
from html.parser import HTMLParser

URL = os.environ.get(
    "CENTS_URL",
    "https://testcisia.it/calendario.php?tolc=cents&l=gb&lingua=inglese")
NTFY = os.environ.get("CENTS_NTFY", "https://ntfy.sh")
ARALIK = int(os.environ.get("CENTS_ARALIK", "60"))  # saniye
HATA_ESIGI = 10  # art arda bu kadar hatadan sonra uyarı gönderilir
KAPALI = ("NOT LONGER AVAILABLE", "NO LONGER AVAILABLE", "NOT BOOKABLE",
          "POSTI ESAURITI", "NON PRENOTABILE", "ISCRIZIONI CHIUSE")
ACIK = ("AVAILABLE SEATS", "POSTI DISPONIBILI")
AYAR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "cents_takip_ayar.json")


DURUM = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "cents_durum.json")
TEK_HATA_ESIGI = 3


class Tablo(HTMLParser):
    def __init__(self):
        super().__init__()
        self.satirlar, self.satir, self.hucre = [], None, None

    def _hucre_bitir(self):
        if self.hucre is not None and self.satir is not None:
            self.satir.append(" ".join("".join(self.hucre).split()))
        self.hucre = None

    def _satir_bitir(self):
        self._hucre_bitir()
        if self.satir:
            self.satirlar.append(self.satir)
        self.satir = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._satir_bitir()
            self.satir = []
        elif tag in ("td", "th"):
            self._hucre_bitir()
            self.hucre = []

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._hucre_bitir()
        elif tag in ("tr", "table"):
            self._satir_bitir()

    def handle_data(self, data):
        if self.hucre is not None:
            self.hucre.append(data)


def oturumlari_oku(html):
    """Evden sınav satırlarını döndürür; tablo tanınmazsa hata verir."""
    t = Tablo()
    t.feed(html)
    t._satir_bitir()
    if not any("CENT@" in s[0].upper() or s[0].upper() in ("FORMAT", "MODALITÀ")
               for s in t.satirlar):
        raise ValueError("Takvim tablosu bulunamadı (sayfa değişmiş olabilir)")
    sonuc = {}
    for s in t.satirlar:
        if s[0].upper() not in ("CENT@HOME", "CENT@CASA"):
            continue
        if len(s) < 8:
            raise ValueError("Tablo düzeni değişmiş: " + " | ".join(s))
        _, uni, _, _, son, yer, durum, tarih = s[:8]
        d = durum.upper()
        if any(k in d for k in KAPALI):
            hal = "kapali"
        elif any(a in d for a in ACIK):
            hal = "acik"
        else:
            hal = "bilinmiyor"
        sonuc[uni + "|" + tarih] = dict(
            uni=uni, tarih=tarih, son=son, yer=yer, durum=durum, hal=hal)
    return sonuc


def sayfayi_al():
    istek = urllib.request.Request(URL, headers={
        "User-Agent": "Mozilla/5.0 (CEnT-S takvim takibi)",
        "Cache-Control": "no-cache"})
    with urllib.request.urlopen(istek, timeout=30) as y:
        return y.read().decode("utf-8", "replace")


def bildir(konu, baslik, mesaj, oncelik=3):
    veri = json.dumps(dict(topic=konu, title=baslik, message=mesaj,
                           priority=oncelik, click=URL)).encode("utf-8")
    istek = urllib.request.Request(
        NTFY, data=veri, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(istek, timeout=30):
        pass


def karsilastir(eski, yeni, ilk):
    """Gönderilecek (baslik, mesaj, oncelik) listesini çıkarır."""
    cikti = []
    for k, o in yeni.items():
        onceki = eski.get(k)
        if onceki and onceki["hal"] == o["hal"]:
            continue
        bilgi = (f"{o['uni']}\nSınav: {o['tarih']}\nSon başvuru: {o['son']}"
                 f"\nYer: {o['yer']}\nDurum: {o['durum']}")
        if o["hal"] == "acik":
            cikti.append(("CEnT-S@Home BAŞVURUSU AÇIK", bilgi, 5))
        elif o["hal"] == "bilinmiyor":
            cikti.append(("CEnT-S@Home: durum değişti, takvime bakın", bilgi, 5))
        elif onceki is None and not ilk:
            cikti.append(("CEnT-S@Home: yeni tarih listede (şu an kapalı)",
                          bilgi, 4))
    return cikti


def ayar_oku():
    if os.path.exists(AYAR):
        with open(AYAR, encoding="utf-8") as f:
            return json.load(f)
    ayar = {"konu": "cents-" + secrets.token_hex(8)}
    with open(AYAR, "w", encoding="utf-8") as f:
        json.dump(ayar, f)
    return ayar


def yaz(m):
    print(datetime.now().strftime("%d.%m %H:%M:%S"), m, flush=True)


def tek_kontrol():
    """Bir kez kontrol eder, durumu dosyada saklar."""
    konu = os.environ.get("CENTS_KONU", "").strip()
    if not konu:
        sys.exit("CENTS_KONU tanımlı değil: GitHub'da bu adla bir secret ekleyin.")
    elle = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    durum = {"oturumlar": None, "hata": 0}
    if os.path.exists(DURUM):
        with open(DURUM, encoding="utf-8") as f:
            durum = json.load(f)
    try:
        yeni = oturumlari_oku(sayfayi_al())
    except Exception as e:
        yaz(f"Takvim okunamadı: {e}")
        onceki = durum["hata"]
        durum["hata"] = min(onceki + 1, TEK_HATA_ESIGI)
        if elle or (onceki < TEK_HATA_ESIGI == durum["hata"]):
            bildir(konu, "CEnT-S takibi takvimi okuyamıyor",
                   f"Takvime elle bakın. Hata: {e}", 5)
    else:
        if durum["hata"] >= TEK_HATA_ESIGI:
            bildir(konu, "CEnT-S takibi yeniden çalışıyor", "Takvim okunuyor.")
        eski = durum["oturumlar"]
        for b in karsilastir(eski or {}, yeni, eski is None):
            bildir(konu, *b)
            yaz("BİLDİRİM: " + b[0])
        acik = sum(o["hal"] == "acik" for o in yeni.values())
        ozet = f"{len(yeni)} evden oturum, {acik} açık"
        yaz(ozet)
        if elle:
            bildir(konu, "CEnT-S takibi çalışıyor", ozet)
        # Yalnızca hal saklanır; yer sayısı her değiştiğinde kayıt oluşmasın.
        durum = {"oturumlar": {k: {"hal": o["hal"]} for k, o in yeni.items()},
                 "hata": 0}
    # Ay bilgisi ayda en az bir kayıt oluşturur; hareketsiz depolarda
    # GitHub zamanlanmış çalışmaları kapatabiliyor.
    durum["ay"] = datetime.now().strftime("%Y-%m")
    with open(DURUM, "w", encoding="utf-8") as f:
        json.dump(durum, f, ensure_ascii=False, indent=1, sort_keys=True)


def main():
    if "--bir" in sys.argv:
        return tek_kontrol()
    konu = ayar_oku()["konu"]
    print("ntfy uygulamasında abone olacağınız konu:", konu, flush=True)
    if "--test" in sys.argv:
        bildir(konu, "Deneme bildirimi", "CEnT-S takibi telefonunuza ulaşıyor.", 5)
        print("Deneme bildirimi gönderildi.")
        return
    eski, ilk, hata = {}, True, 0
    while True:
        try:
            yeni = oturumlari_oku(sayfayi_al())
            if hata >= HATA_ESIGI:
                bildir(konu, "CEnT-S takibi yeniden çalışıyor", "Takvim okunuyor.")
            hata = 0
            for b in karsilastir(eski, yeni, ilk):
                bildir(konu, *b)
                yaz("BİLDİRİM: " + b[0] + " / " + b[1].replace("\n", ", "))
            # Bildirim gönderilemezse buraya gelinmez, sonraki turda yeniden denenir.
            eski, ilk = yeni, False
            acik = sum(o["hal"] == "acik" for o in yeni.values())
            yaz(f"{len(yeni)} evden oturum, {acik} açık")
        except Exception as e:
            hata += 1
            yaz(f"Hata ({hata}): {e}")
            if hata == HATA_ESIGI:
                try:
                    bildir(konu, "CEnT-S takibi takvimi okuyamıyor",
                           f"Takvime elle bakın. Hata: {e}", 5)
                except Exception:
                    pass
        time.sleep(ARALIK)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nTakip durduruldu.")
