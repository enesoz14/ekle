from src.ai_local import matcher
from types import SimpleNamespace as N

def test_belge_basi_ek_numarasi_pdf_tire_glifleriyle():
    """KUSUR-64: yumuşak tire/en tire içeren 'EK­1' de ek numarası sayılır."""
    for tire in ("-", "­", "–", "‑", "−"):
        c = N(head=f"ek{tire}1 sözleşme", folded="")
        assert matcher._text_annex_nos(c) == {1}, repr(tire)
