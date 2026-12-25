# test_data — beklenen sonuçlar (alt ajanların doğrulama referansı)

Yeniden üretmek için: `.venv\Scripts\python.exe scripts\make_test_data.py`

## dilekce_ornek.docx
| Bulgu | Beklenen |
|---|---|
| Satır içi atıflar | `(EK-1)` kira sözleşmesi, `(EK-1)` ihtarname, `(EK-3)` faturalar |
| Doğal dil atfı | "dilekçemiz ekinde sunulan 18.04.2024 tarihli banka dekontu" (numarasız) |
| Delil listesi | DELİLLER: 1-Kira Sözleşmesi, 2-İhtarname, 3-Faturalar, 4-Banka dekontu, 5-Tanık/bilirkişi… (5. madde belge değil) |
| Tutarlılık | `DUPLICATE_NUMBER` (EK-1 ×2), `SKIPPED_NUMBER` (EK-2 yok) |
| Önerilen düzeltme (okuma sırası) | Kira=EK-1, İhtarname=EK-2, Faturalar=EK-3, Dekont=EK-4 |
| Delil tablosu | Yok → `has_evidence_table=False` |

## client_folder/
| Dosya | Sayfa | Dil | Beklenen eşleşme |
|---|---|---|---|
| kira_sozlesmesi.pdf | 2 | tr | EK-1 (01.03.2024, 85.000 TL) |
| ihtar_ve_dekont_birlesik.pdf | 2 | tr | **auto-split**: s.1 İhtarname → EK-2, s.2 Dekont → EK-4 (18.04.2024, 85.000 TL) |
| invoice_INV-2024-117.pdf | 1 | en | EK-3 Belge No. 1 (12.04.2024, USD 9,000) — çeviri |
| faturalar.zip → invoice_INV-2024-118.pdf | 1 | en | EK-3 Belge No. 2 (12.04.2024, USD 6,000) — çeviri. İki fatura toplamı 15.000 USD |
| taranmis_makbuz_egik.pdf | 1 | tr | Metin katmanı yok, ~4° eğik → OCR+deskew. Dilekçede geçmiyor → **açıkta kalan** |
| vekaletname.pdf | 1 | tr | Dilekçede geçmiyor → **açıkta kalan** |

## Beklenen damga dizilimi (EK-3)
`EK-3 Belge No. 1 TR` → `EK-3 Belge No. 1 Orijinal` → `EK-3 Belge No. 2 TR` → `EK-3 Belge No. 2 Orijinal`
