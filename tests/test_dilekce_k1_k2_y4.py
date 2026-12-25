"""Dilekçe ek-atfı tespiti: K1 (aralık / çoklu atıf + birim koruması), K2 (başka belgenin eki) ve Y4 (dilekçe türü,
kural kısmı). Ollama gerekmez; yalnız kural tabanlı yol."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.models.schemas import FileType, ReferenceKind
from src.parsers import petition_analyzer as pa


def _an(paras, **kw):
    return pa.analyze_paragraphs(list(paras), Path("x.docx"), FileType.DOCX, use_llm=False, **kw)


def _nums(a):
    return sorted(x.annex_number for x in a.annexes)


def _foreign(a):
    """Sorulan şüpheli atıfların numaraları (aralığın sıfır uzunluklu orta numaraları sayılmaz)."""
    return sorted({r.annex_number for r in a.foreign_references if r.char_start != r.char_end})


def _types(a):
    return {i.type.value for i in a.issues}


def _inline(a):
    """(numara, ham metin) çiftleri, konum sırasıyla."""
    refs = [r for x in a.annexes for r in x.references if r.kind == ReferenceKind.INLINE_TAG]
    refs.sort(key=lambda r: (r.paragraph_index, r.char_start, r.char_end))
    return [(r.annex_number, r.raw_text) for r in refs]


# --------------------------------------------------------------------------- K1: aralık ve çoklu atıf

@pytest.mark.parametrize("text, expected", [
    ("Faturalar Ek 1 ve 2 olarak sunulmuştur.", [1, 2]),
    ("Faturalar Ek 1, 2 ve 3 ile ortaya konulmuştur.", [1, 2, 3]),
    ("Faturalar Ek 2, 3 ve 4 olarak sunulmuştur.", [2, 3, 4]),
    ("Faturalar EK 1-4'te yer almaktadır.", [1, 2, 3, 4]),
    ("Faturalar EK 1–3 arasında sunulmuştur.", [1, 2, 3]),
    ("Faturalar Ek 2 ila 4'te yer almaktadır.", [2, 3, 4]),
    ("Faturalar Ek 1 ile 2'de gösterilmiştir.", [1, 2]),                       # "ile": iki ayrı ek, aralık DEĞİL
    ("Faturalar Ek 1, 2, 3 ve 4 numaralı belgelerle sabittir.", [1, 2, 3, 4]),
    ("Faturalar Ek 1 ve 2.", [1, 2]),
    ("Faturalar Ek 1 ve 2", [1, 2]),
    ("Faturalar (Ek 1 ve 2 ile) sabittir.", [1, 2]),
    ("Faturalar Ek-1'den Ek-4'e kadar sunulmuştur.", [1, 2, 3, 4]),
    ("Faturalar Ek-1'den 4'e kadar sunulmuştur.", [1, 2, 3, 4]),
    ("Faturalar EK-1'den EK-3'e kadar, ödemeler ise EK-4'ten EK-6'ya kadar sunulmuştur.", [1, 2, 3, 4, 5, 6]),
    ("Faturalar Ek-1 ile Ek-4 arası belgelerdir.", [1, 2, 3, 4]),
    ("Faturalar Ek-1 – Ek-4 arasındaki belgelerdir.", [1, 2, 3, 4]),
    ("Faturalar Ek 1 ve Ek 5 arasındaki belgelerdir.", [1, 2, 3, 4, 5]),
    ("Faturalar EK 1 ile EK 4 arasındaki tüm belgelerde yer almaktadır.", [1, 2, 3, 4]),
])
def test_k1_range_and_multi_reference_is_complete_and_clean(text, expected):
    a = _an([text])
    assert _nums(a) == expected
    assert not a.foreign_references
    if expected[0] == 1:
        # doğru numaralı (1'den başlayan, boşluksuz) dilekçede yanlış "atlanan numara" ve numara önerisi çıkmamalı
        assert not a.issues and a.proposed_fix is None
    else:
        # P1/S25: ayar yokken 2'den tutarlı başlayan dilekçede EK-1 uyarısı yerine "önceki dilekçenin devamı mı?" sorusu çıkar
        assert a.devam_adayi_ilk_no == expected[0] and not a.issues and a.proposed_fix is None
        # soruya Hayır denince eski davranış: yalnız GERÇEK eksik (EK-1) bildirilir; aralığın içi "atlanmış" sayılmaz
        b = _an([text], devam_cevabi="hayir")
        assert b.devam_adayi_ilk_no is None
        assert [i.annex_numbers for i in b.issues] == [[n for n in range(1, expected[0])]]


def test_k1_range_middle_numbers_are_zero_length_references():
    a = _an(["Faturalar Ek-1'den Ek-4'e kadar sunulmuştur."])
    refs = [r for x in a.annexes for r in x.references]
    mid = sorted((r.annex_number, r.char_start, r.char_end, r.raw_text) for r in refs if r.char_start == r.char_end)
    assert [m[0] for m in mid] == [2, 3]
    assert all(m[3] == "" for m in mid)
    real = {r.annex_number: r.raw_text for r in refs if r.char_start != r.char_end}
    assert real == {1: "Ek-1", 4: "Ek-4"}


def test_k1_bare_number_reference_raw_text_is_digits_only():
    a = _an(["Faturalar Ek 1 ve 2 olarak sunulmuştur."])
    assert _inline(a) == [(1, "Ek 1"), (2, "2")]
    b = _an(["Faturalar EK 1-4'te yer almaktadır."])
    assert _inline(b) == [(1, "EK 1"), (2, ""), (3, ""), (4, "4")]


def test_k1_ile_between_two_tags_is_not_a_range():
    a = _an(["Faturalar Ek-1 ile Ek-3 uyarınca ödenmiştir.", "Makbuz (EK-2) sunulmuştur."])
    assert _nums(a) == [1, 2, 3]
    refs = [r for x in a.annexes for r in x.references]
    assert not [r for r in refs if r.char_start == r.char_end]   # "ile" aralık orta numarası üretmez


def test_k1_two_ranges_in_one_sentence_do_not_merge():
    a = _an(["Faturalar EK-1'den EK-3'e kadar, ödeme belgeleri ise EK-5'ten EK-7'ye kadar sunulmuştur.",
             "Ayrıca makbuz (EK-4) vardır."])
    assert _nums(a) == [1, 2, 3, 4, 5, 6, 7]


@pytest.mark.parametrize("text", [
    "Davalıya Ek 3 gün süre verilmiştir.",
    "Davalıya EK 3 GÜN süre verilmiştir.",
    "Ek 2 adet ihtarname çıkarılmıştır.",
    "EK 5 kalem mal teslim edilmiştir.",
    "Ek 6 ay süre verilmiştir.",
    "Ek 2 yıl çalışmıştır.",
    "Ek 4 hafta mehil istenmiştir.",
    "Ek 3 saat mesai yapılmıştır.",
    "Ek 2 kişi görevlendirilmiştir.",
    "Ek 3 kez ihtar edilmiştir.",
    "Kanunun Ek 2. maddesi uyarınca ceza indirimi yapılır.",
    "Kanunun EK 2. Maddesi uyarınca ceza indirimi yapılır.",
    "Bu fıkra Ek 1 bent hükmüne aykırıdır.",
    "Ek 5 TL ödenmelidir.",
    "Ek 5 %20 faiz uygulanmıştır.",
    "Ek 5 ABD Doları ödenmelidir.",
    "Ek 2 milyon TL ödenmelidir.",
    "1 numaralı ek protokol ihlal edilmiştir.",
    "1 No'lu Ek Protokol ihlal edilmiştir.",
    "2 nolu ek sözleşme uyarınca ödeme yapılır.",
    "Taraflar ek karar almıştır; ek ödeme 5 gündür.",
])
def test_k1_unit_guard_and_ek_document_names_are_not_references(text):
    a = _an([text])
    assert a.annexes == [] and a.foreign_references == [] and not a.issues


def test_k1_unit_guard_does_not_swallow_real_annex_before_it():
    # "Ek 1 ve 2 gün sonra": 2 bir gün sayısıdır, atıf değil; Ek 1 kalır
    a = _an(["Faturalar Ek 1 ve 2 gün sonra sunulmuştur."])
    assert _nums(a) == [1]
    a = _an(["Faturalar Ek 1, 5 kişi tanıktır."])
    assert _nums(a) == [1]


@pytest.mark.parametrize("text", [
    "Faturalar Ek 1 ve 12.03.2024 tarihlidir.",       # tarih parçası
    "Faturalar EK-1, 2022 yılına aittir.",            # yıl
    "Faturalar EK-1 - 15 Mart tarihli düzenlenmiştir.",
    "Faturalar EK-1, 2 ödeme yapılmıştır.",           # bağlamsız çıplak numara (kesme/ayraç/olarak vb. yok)
])
def test_k1_bare_number_needs_reference_context(text):
    a = _an([text])
    assert _nums(a) == [1]


def test_k1_strong_tag_with_sayfa_is_still_a_reference():
    # "EK-5 sayfa 3": açık ayırıcılı etiketten sonra "sayfa" bir birim değil, atfın devamıdır
    a = _an(["Dekont (EK-5 sayfa 3) görülecektir."])
    assert _nums(a) == [5]
    # ama "Ek 2 sayfa dilekçe" ilave sayfa anlamındadır
    assert _an(["Ek 2 sayfa dilekçe sunulmuştur."]).annexes == []


def test_k1_numaralı_ek_form_is_still_a_reference_when_not_a_document_name():
    assert _nums(_an(["Dekont 1 nolu ek olarak sunulmuştur."])) == [1]
    assert _nums(_an(["Dekont 1 numaralı ek olarak sunulmuştur."])) == [1]


def test_k1_ek_protocol_in_a_normal_annex_sentence_does_not_hide_the_annex():
    a = _an(["Ek-1 Protokol uyarınca ödeme yapılmıştır."])      # OK-030: etiket Ek-1, ardından "Protokol"
    assert _nums(a) == [1]


# --------------------------------------------------------------------------- K2: başka belgenin eki

_OWN = "Ihtarname (EK-1) gönderilmiştir."


@pytest.mark.parametrize("sentence, number", [
    ("Sözleşmenin Ek-2'si olan fiyat listesine göre bedel belirlenmiştir.", 2),
    ("Teknik Şartnamenin Ek-3'ünde yer alan kriterler karşılanmamıştır.", 3),
    ("İhale Uygulama Yönetmeliği Ek-4'te yer alan standart form kullanılmıştır.", 4),
    ("Poliçenin Ek-5'i uyarınca teminat verilmiştir.", 5),
    ("Protokolün EK-A'sında teslim takvimi düzenlenmiştir.", 1),
    ("Kanunun Ek-6'sında cezai şart düzenlenmemiştir.", 6),
    ("Genelgenin Ek-7'sinde oran belirlenmiştir.", 7),
    ("Tebliğin Ek-8 sayılı cetvelinde oran yer almaktadır.", 8),
    ("İhale dokümanının Ek-9'unda birim fiyat tarifesi vardır.", 9),
    ("Mutabakat zaptının Ek-10'u gereğince ödeme yapılacaktır.", 10),
    ("Teklifin Ek-11'inde fiyat belirtilmiştir.", 11),
    ("Anlaşmanın Ek-12'si gereğince ödeme yapılır.", 12),
    ("Genel Şartların Ek-16'sında sigortalı hakları sayılmıştır.", 16),
    ("Alt yüklenici sözleşmesinin Ek-13 olarak düzenlenen teslim programı gecikmiştir.", 13),
    ("Sözleşmeye Ek-14 olarak eklenen protokol geçerlidir.", 14),
    ("Toplu İş Sözleşmesinin Ek-15 cetvelinde kıdem zammı gösterilmiştir.", 15),
])
def test_k2_other_documents_annex_is_asked_not_counted(sentence, number):
    a = _an([_OWN, sentence, "Banka dekontu (EK-2) sunulmuştur."])
    assert number in _foreign(a)
    # başka belgenin eki bu dilekçenin eki sayılmaz: numaralar bozulmaz, öneri çıkmaz
    assert _nums(a) == [1, 2]
    assert not a.issues and a.proposed_fix is None


def test_k2_other_document_annex_with_same_number_as_own_annex_is_not_counted_at_that_position():
    paras = [_OWN, "Sözleşmenin Ek-1'i olan fiyat listesine göre bedel belirlenmiştir."]
    a = _an(paras)
    assert _nums(a) == [1] and _foreign(a) == [1]
    # kendi ek yalnız ilk paragraftaki; ikinci paragrafta ek sayılan atıf yok
    own_refs = [r for x in a.annexes for r in x.references]
    assert {r.paragraph_index for r in own_refs} == {0}
    assert [r.paragraph_index for r in a.foreign_references] == [1]


@pytest.mark.parametrize("sentence, number", [
    ("Davalının EK-7 olarak sunduğu belge sahtedir.", 7),
    ("Karşı tarafça sunulan Ek-4 belge delil değeri taşımaz.", 4),
    ("Davalı tarafından sunulan Ek-4 belge geçersizdir.", 4),
    ("Karşı vekil tarafından dosyaya sunulan Ek-9 e-posta çıktısı delil değildir.", 9),
    ("Davalı vekilince ibraz edilen Ek-2 evrakın aslı yoktur.", 2),
    ("Davacı vekilinin Ek-5 olarak sunduğu fotoğraflar kabul edilmemektedir.", 5),
    ("Dava dilekçemiz ekinde EK-6 olarak sunulan sözleşme feshedilmiştir.", 6),
    ("Cevap dilekçesi ekinde sunulan Ek-8 belge geçersizdir.", 8),
    ("Davacı tarafın 10.04.2024 tarihli dilekçesine ekli Ek-12 fatura mesnetsizdir.", 12),
    ("Karşı tarafın 14.02.2024 tarihli beyan dilekçesi ekindeki Ek-5 makbuz sahtedir.", 5),
])
def test_k2_counterparty_or_previous_petition_annex_is_asked(sentence, number):
    a = _an([_OWN, sentence])
    assert number in _foreign(a)
    assert _nums(a) == [1]
    assert not a.issues and a.proposed_fix is None


@pytest.mark.parametrize("sentence, number", [
    ("İşbu dilekçemize Ek-3 olarak sunulan fatura bedeli gösterir.", 3),
    ("Delil listemize Ek-3 olarak eklenen fatura ödemeyi gösterir.", 3),
    ("Dilekçemize Ek-3 olarak sunuyoruz.", 3),
    ("Müvekkilin Ek-3 olarak sunduğu fotoğraflar delildir.", 3),
    ("Müvekkilimiz tarafından sunulan Ek-3 fotoğraflar delildir.", 3),
    ("Tarafımızca sunulan Ek-3 fotoğraflar delildir.", 3),
    ("Davalıya gönderilen ihtarname (EK-3) tebliğ edilmiştir.", 3),
    ("Davalı ile yapılan sözleşme (EK-3) feshedilmiştir.", 3),
    ("Davalının borcunu gösteren dekont (EK-3) sunulmuştur.", 3),
    ("Kira sözleşmesinin (EK-3) 3. maddesi gereği ödeme yapılır.", 3),
    ("Kira sözleşmesi Ek-3 olarak sunulmuştur.", 3),
    ("Sözleşmeyi Ek-3 olarak sunuyoruz.", 3),
    ("İhtarnamemiz (EK-3) davalıya tebliğ edilmiştir.", 3),
    ("Poliçe (EK-3) ile teminat verilmiştir.", 3),
    ("Davalıya sunulan Ek-3 ihtarname tebliğ edilmiştir.", 3),          # davalıya YÖNELİK: karşı tarafın eki değil
])
def test_k2_own_annexes_stay_own(sentence, number):
    a = _an([_OWN, "Makbuz (EK-2) sunulmuştur.", sentence])
    assert _nums(a) == [1, 2, 3]
    assert not a.foreign_references and not a.issues


def test_k2_foreign_key_stability_and_user_can_include_it():
    paras = ["Sözleşme (EK-1) imzalanmıştır.",
             "İhtarname (EK-2) ile Sözleşmenin Ek-9'u olan form (EK-3) ile birlikte sunulmuştur."]
    a = _an(paras)
    assert _foreign(a) == [9]
    ref = next(r for r in a.foreign_references if r.annex_number == 9)
    key = pa.foreign_key(a, ref)
    assert key == (1, 1)       # paragraf 1'de EK-2'den sonra gelen ikinci etiket; numara düzeltmesinden bağımsız
    b = _an(paras, include_foreign={key})
    assert _nums(b) == [1, 2, 3, 9] and not b.foreign_references
    assert isinstance(key, tuple) and all(isinstance(x, int) for x in key)     # kayıtlı davalar (int, int) saklar


def test_k2_foreign_range_group_is_fully_asked():
    a = _an([_OWN, "Davalının Ek 2 ve 3 olarak sunduğu belgeler sahtedir."])
    assert _foreign(a) == [2, 3] and _nums(a) == [1]


# --------------------------------------------------------------------------- Y4: dilekçe türü

@pytest.mark.parametrize("paras, expected", [
    (["DAVA DİLEKÇESİ"], "dava"),
    (["ANKARA 3. ASLİYE HUKUK MAHKEMESİ'NE", "DAVACI : Ali Veli", "DAVALI : Ahmet Yılmaz",
      "KONU : Alacak davasının açılması ve talepleri", "AÇIKLAMALAR"], "dava"),
    (["CEVAP DİLEKÇESİ"], "cevap"),
    (["KONU : Dava dilekçesine cevaplarımızın sunulmasından ibarettir."], "cevap"),
    (["CEVAPLARIMIZIN SUNULMASI"], "cevap"),
    (["CEVABA CEVAP DİLEKÇESİ"], "cevaba_cevap"),
    (["REPLİK DİLEKÇESİ"], "cevaba_cevap"),
    (["KONU: Davalının cevap dilekçesine karşı beyanlarımızdır."], "cevaba_cevap"),
    (["İKİNCİ CEVAP DİLEKÇESİ"], "ikinci_cevap"),
    (["DÜPLİK DİLEKÇESİ"], "ikinci_cevap"),
    (["BEYAN DİLEKÇESİ"], "beyan"),
    (["BEYANLARIMIZ"], "beyan"),
    (["İSTİNAF DİLEKÇESİ"], "istinaf"),
    (["TEMYİZ DİLEKÇESİ"], "temyiz"),
    (["İTİRAZ DİLEKÇESİ"], "itiraz"),
    (["BİLİRKİŞİ RAPORUNA İTİRAZ DİLEKÇESİ"], "bilirkisi_itiraz"),
    (["KONU: Bilirkişi raporuna itirazlarımızdır."], "bilirkisi_itiraz"),
])
def test_y4_petition_type_is_detected_from_title_or_subject(paras, expected):
    assert pa.detect_petition_type(paras) == expected
    assert _an(paras + ["Fatura (EK-1) sunulmuştur."]).petition_type == expected


@pytest.mark.parametrize("paras", [
    [],
    ["Fatura (EK-1) sunulmuştur."],
    # gövde cümlesi başlık sayılmaz
    ["Taraflar arasındaki ilişkiyi gösteren yazışmalar (EK-1) mevcuttur.",
     "Dava dilekçemiz ekinde EK-6 olarak sunulan sözleşme feshedilmiştir."],
    # etiket satırları ("DAVA :", "DAVACI :") tür vermez
    ["DAVACI : Ali Veli", "DAVALI : Ahmet Yılmaz", "DAVA : Alacak", "AÇIKLAMALAR"],
])
def test_y4_unknown_type_stays_none(paras):
    assert pa.detect_petition_type(paras) is None
    assert _an(paras + ["Fatura (EK-1) sunulmuştur."]).petition_type is None


def test_y4_type_only_looked_for_in_first_paragraphs():
    paras = ["Metin satırı."] * 16 + ["DAVA DİLEKÇESİ"]
    assert pa.detect_petition_type(paras) is None


@pytest.mark.parametrize("title, sentence, own", [
    ("DAVA DİLEKÇESİ", "Dava dilekçemize Ek-2 olarak sunulan sözleşme borcu doğurmuştur.", True),
    ("DAVA DİLEKÇESİ", "Dava dilekçemiz ekinde Ek-2 olarak sunulan sözleşme borcu doğurmuştur.", True),
    ("CEVAP DİLEKÇESİ", "Cevap dilekçemize Ek-2 olarak sunulan banka yazısı geçerlidir.", True),
    ("CEVABA CEVAP DİLEKÇESİ", "Cevaba cevap dilekçemize Ek-2 olarak sunduğumuz banka yazısı geçerlidir.", True),
    ("REPLİK DİLEKÇESİ", "Replik dilekçemize Ek-2 olarak sunulan e-posta kayıtları iddiaları çürütür.", True),
    ("İSTİNAF DİLEKÇESİ", "İstinaf dilekçemize Ek-2 olarak sunulan emsal karar örneği dosyadadır.", True),
    ("BEYAN DİLEKÇESİ", "Beyan dilekçemize Ek-2 olarak sunulan sözleşme borcu doğurmuştur.", True),
    # tür uyuşmuyor: cevap dilekçesinde "dava dilekçemize" önceki dilekçedir
    ("CEVAP DİLEKÇESİ", "Dava dilekçemize Ek-2 olarak sunulan sözleşme borcu doğurmuştur.", False),
    ("CEVABA CEVAP DİLEKÇESİ", "Cevap dilekçemize Ek-2 olarak sunulan banka yazısı geçerlidir.", False),
    ("İSTİNAF DİLEKÇESİ", "İlk derece mahkemesine sunduğumuz dava dilekçemize Ek-2 olarak eklenen sözleşme.", False),
    # aynı tür ama önceki bir dilekçeyi gösteren tarih
    ("DAVA DİLEKÇESİ", "10.04.2024 tarihli dava dilekçemize Ek-2 olarak sunulan sözleşme.", False),
    # üçüncü kişi anlatımı kendi dilekçesi sayılmaz
    ("CEVAP DİLEKÇESİ", "Dava dilekçesinin Ek-2'si olarak sunulan sözleşme imzasızdır.", False),
])
def test_y4_type_decides_whether_petition_qualified_reference_is_own(title, sentence, own):
    a = _an([title, "Ihtarname (EK-1) gönderilmiştir.", sentence])
    if own:
        assert _nums(a) == [1, 2] and not a.foreign_references and not a.issues
    else:
        assert _nums(a) == [1] and _foreign(a) == [2]


def test_y4_unknown_type_keeps_todays_behaviour_asks_user():
    a = _an(["Ihtarname (EK-1) gönderilmiştir.", "Dava dilekçemize Ek-2 olarak sunulan sözleşme borcu doğurmuştur."])
    assert a.petition_type is None
    assert _nums(a) == [1] and _foreign(a) == [2]


# --------------------------------------------------------------------------- Word güncelleyici ile uyum

def _make_docx(path, paras):
    from docx import Document
    d = Document()
    for p in paras:
        d.add_paragraph(p)
    d.save(str(path))


def _docx_text(path):
    from docx import Document
    return [p.text for p in Document(str(path)).paragraphs]


def test_docx_update_rewrites_bare_number_in_multi_reference(tmp_path):
    from src.parsers import docx_updater as du

    src_path = tmp_path / "d.docx"
    out_path = tmp_path / "out.docx"
    _make_docx(src_path, ["Sözleşme (EK-1) imzalanmıştır.", "Faturalar Ek 3 ve 4 olarak sunulmuştur."])
    a = pa.analyze_petition(src_path, use_llm=False, ocr_quotes=False)
    assert _nums(a) == [1, 3, 4] and _types(a) == {"skipped_number"}
    assert _inline(a)[-1] == (4, "4")                               # çıplak numara: ham metin yalnız rakam
    assert a.proposed_fix and {k: v for k, v in a.proposed_fix.mapping.items() if k != v} == {3: 2, 4: 3}
    du.apply_numbering_fix(src_path, a, a.proposed_fix, out_path)
    assert _docx_text(out_path) == ["Sözleşme (EK-1) imzalanmıştır.", "Faturalar Ek 2 ve 3 olarak sunulmuştur."]
    b = pa.analyze_petition(out_path, use_llm=False, ocr_quotes=False)
    assert _nums(b) == [1, 2, 3] and not b.issues and b.proposed_fix is None


def test_docx_update_with_range_middle_numbers(tmp_path):
    from src.parsers import docx_updater as du

    src_path = tmp_path / "d.docx"
    out_path = tmp_path / "out.docx"
    _make_docx(src_path, ["Sözleşme (EK-1) imzalanmıştır.", "Faturalar Ek-3'ten Ek-5'e kadar sunulmuştur."])
    a = pa.analyze_petition(src_path, use_llm=False, ocr_quotes=False)
    assert _nums(a) == [1, 3, 4, 5]
    fix = a.proposed_fix
    assert fix and {k: v for k, v in fix.mapping.items() if k != v} == {3: 2, 4: 3, 5: 4}
    # orta numaranın (4) sıfır uzunluklu referansı güncelleyiciye gitmez; yalnız yazılı iki uç değişir
    assert all(r.char_start != r.char_end for r in fix.affected_references)
    du.apply_numbering_fix(src_path, a, fix, out_path)
    assert _docx_text(out_path)[1] == "Faturalar Ek-2'ten Ek-4'e kadar sunulmuştur."
    b = pa.analyze_petition(out_path, use_llm=False, ocr_quotes=False)
    assert _nums(b) == [1, 2, 3, 4] and not b.issues


def test_docx_other_document_annex_is_left_untouched_by_numbering_fix(tmp_path):
    from src.parsers import docx_updater as du

    src_path = tmp_path / "d.docx"
    out_path = tmp_path / "out.docx"
    paras = ["Sözleşme (EK-1) imzalanmıştır.", "Teknik Şartnamenin Ek-3'ünde kriter vardır.",
             "Banka dekontu (EK-3) sunulmuştur."]
    _make_docx(src_path, paras)
    a = pa.analyze_petition(src_path, use_llm=False, ocr_quotes=False)
    assert _nums(a) == [1, 3] and _foreign(a) == [3]
    # Numara önerisi emniyeti: sorulan (cevapsız) atıf (şartnamenin Ek-3'ü) önerinin numara aralığındayken öneri üretilmez;
    # kullanıcı "bu dilekçenin eki değil" deyince (cevaplandı) öneri hesaplanır ve Word düzeltmesi şartname atfına dokunmaz
    assert a.proposed_fix is None
    pa.refresh_numbering_fix(a, {pa.foreign_key(a, r) for r in a.foreign_references})
    fix = a.proposed_fix
    assert fix and fix.mapping.get(3) == 2
    du.apply_numbering_fix(src_path, a, fix, out_path)
    out = _docx_text(out_path)
    assert out[1] == paras[1]                       # şartnamenin eki dokunulmadı
    assert out[2] == "Banka dekontu (EK-2) sunulmuştur."


# --------------------------------------------------------------------------- S3: kesme işaretli özel belge adının eki

_ILK = "Davaya konu ihtarname (EK-1) tebliğ edilmiştir."


@pytest.mark.parametrize("cumle, no", [
    ("Hizmet Sözleşmesi'nin Ek-2'sinde yer alan bedel esas alınmıştır.", 2),
    ("Hizmet Sözleşmesi’nin Ek-2’sinde yer alan bedel esas alınmıştır.", 2),
    ("Hizmet Sözleşmesiʼnin Ek-2’sinde yer alan bedel esas alınmıştır.", 2),
    ("Hizmet Sözleşmesi`nin Ek-2`sinde yer alan bedel esas alınmıştır.", 2),
    ("İş Birliği Protokolü'nün Ek-4 numaralı fiyat listesinde yazılıdır.", 4),
    ("İş Birliği Protokolü’nün Ek-4 no'lu fiyat listesinde yazılıdır.", 4),
    ("Şartname'nin Ek-3'ü uyarınca teslim yapılmıştır.", 3),
    ("Yönetmelik'in Ek-1'i uyarınca başvuru yapılmıştır.", 1),
    ("Sözleşme'de yer alan Ek-2 uyarınca bedel belirlenmiştir.", 2),
    ("Sözleşme’nin eki olan Ek-2 fiyat listesini içerir.", 2),
    ("Kira Sözleşmesi'ne ek Ek-2 depozito bedelini düzenler.", 2),
])
def test_s3_kesme_isaretli_ozel_belge_adinin_eki_baska_belge(cumle, no):
    a = _an([_ILK, cumle])
    assert _nums(a) == [1] and _foreign(a) == [no]


def test_s3_ayni_paragrafta_kendi_eki_ek_kalir_baska_belgeninki_ek_degil():
    a = _an([_ILK, "Bakım Hizmet Sözleşmesi'nin Ek-2'sinde yer alan fiyatlar esas alınmış, dekont ise (EK-2) olarak sunulmuştur."])
    assert _nums(a) == [1, 2] and _foreign(a) == [2]
    assert "duplicate_number" not in _types(a) and a.proposed_fix is None


def test_s3_ag_yolu_ek_n_parantezli_biçim_de_sorulur_ek_sayilmaz():
    a = _an([_ILK, "Hizmet Sözleşmesi'nin Ek (2)'sinde yer alan bedel esas alınmıştır."])
    assert _nums(a) == [1] and [r.annex_number for r in a.candidate_references] == [2]


def test_s3_kendi_ekini_gosteren_kesmesiz_tamlama_bozulmaz():
    a = _an(["Hizmet Sözleşmesi'nin (EK-1) 3. maddesi uyarınca bedel ödenir.", "Dekont (EK-2) sunulmuştur."])
    assert _nums(a) == [1, 2] and _foreign(a) == []
