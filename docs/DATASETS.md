# Datasets: status, licences, what was actually run

| Dataset | Reachable from build sandbox? | Licence | What was run |
|---|---|---|---|
| **PubMedQA** (github.com/pubmedqa/pubmedqa, PQA-L 1000 labelled) | Yes (GitHub) | MIT (repo `LICENSE` copied to `backend/eval/datasets/pubmedqa/`) | `eval/pubmedqa_eval.py` with the *majority* baseline: accuracy **0.552**, macro-F1 **0.237** (552 yes / 338 no / 110 maybe). **No LLM was available**, so no model score exists. PubMedQA measures the *optional LLM*, not the default knowledge base. |
| **OCR-for-Medical-Laboratory-Reports** (xuewenyuan) | Repo yes; **images are on Google Drive → blocked** | Repo contains MIT-licensed code (Faster R-CNN fork, CRNN); **no explicit licence for the image dataset** – obtain the authors' permission before use | Script `eval/medlab_ocr_eval.py` written; mechanics verified on a synthetic fixture only. **No result on the real dataset.** Annotation schema was not inspectable, so the script collects all strings of each annotation – adapt after download. |
| **LabQAR** (doi:10.6084/m9.figshare.29189894) | **No** (figshare/doi.org unreachable) | Unknown – check the figshare page | Script `eval/labqar_eval.py` (catalogue coverage + range-overlap sanity check, schema-tolerant); mechanics verified on a synthetic CSV only. **No result on LabQAR.** |
| Other candidates (not used) | – | check each | FUNSD / SROIE / PubTables-1M (form/receipt/table OCR), MedQA / MedMCQA / BioASQ (biomedical QA), MIMIC-IV (credentialed access; de-identified labs) – none downloaded. |

How to run after downloading: see each script's docstring and `README.md §5`. Datasets are never a substitute for clinical validation, and the app does not depend on them at run time.
