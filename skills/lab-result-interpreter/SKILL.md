---
name: lab-result-interpreter
description: >
  Interpret routine and specialty clinical lab results (HbA1c, Sampson-NIH 2020 lipids, eGFR CKD-EPI 2021, FIB-4, HOMA-IR/TyG, CBC/ANC, TSH/FT4, HBV REACH-B/mPAGE-B, and SI/US unit conversion) via Health Vietnam's zero-auth read-only Remote MCP tools and public methodology dossiers across 8 languages.
  TRIGGER when the user writes /lab-result-interpreter or /interpret-labs or asks to interpret/convert lab values.
license: CC-BY-4.0
metadata:
  author: Health Vietnam (https://github.com/healthvietnam/healthvietnam.com)
  version: "1.2.0"
  source: https://github.com/healthvietnam/healthvietnam.com/tree/main/skills/lab-result-interpreter
triggers:
  - /lab-result-interpreter
  - /interpret-labs
---

# Clinical Lab Result Interpreter (SI & Conventional Units)

> **Source & Attribution:** Adapted from [Health Vietnam](https://github.com/healthvietnam/healthvietnam.com) (`v1.2.0`, licensed under `CC BY 4.0`). Educational reference only — Zero-PHI, read-only Remote MCP (`https://healthvietnam.com/mcp`, 12 tools, zero-auth).

Use this skill when a user shares blood-test or lab numbers (glucose, HbA1c, cholesterol/LDL/HDL/triglycerides, creatinine/uACR, AST/ALT/GGT/platelets, fasting insulin, CBC values, TSH/FT4, or HBsAg/HBV DNA) and wants plain-language educational interpretation, unit conversion, or validated clinical score calculations.

## Supported Clinical Tools (`https://healthvietnam.com/mcp`)

Start with `recommend_clinical_tools` (passing `lab_keys` such as `["creatinine","ast","alt","ggt","platelets","hba1c","tsh","ft4","hbsag"]`) or call `calculate_health_metric` directly. Replace `/en/` with `/` for Vietnamese or `/<lang>/` for `zh`, `th`, `id`, `lo`, `km`, `my`:

| Lab Question | MCP Tool (`calculate_health_metric`) | Clinical Standard | Public Methodology Dossier |
| :--- | :--- | :--- | :--- |
| **HbA1c & Average Glucose (eAG)** | `tool: "hba1c"` | ADAG equation (`%`, `mmol/mol`, `mg/dL`, `mmol/L`) | `https://healthvietnam.com/en/tools/methodology/hba1c` |
| **Cholesterol & Lipid Panel** | `tool: "lipid"` | **Sampson-NIH 2020** LDL (valid up to TG 800 mg/dL), Non-HDL & TC/HDL | `https://healthvietnam.com/en/tools/methodology/lipid` |
| **Kidney Function (eGFR & KFRE)** | `tool: "egfr"`, `tool: "kidney-risk"` | Race-free **CKD-EPI 2021** + KDIGO G1–G5 / A1–A3 & KFRE | `https://healthvietnam.com/en/tools/methodology/egfr` |
| **Liver Fibrosis & Fatty Liver** | `tool: "fib4"` | **FIB-4** (with age >= 65 cutoff `< 2.0`), AST/ALT & **Bedogni FLI** | `https://healthvietnam.com/en/tools/methodology/fib4` |
| **Insulin Resistance (HOMA-IR / TyG)** | `tool: "homa-ir"` | Fasting insulin + glucose / triglycerides + glucose | `https://healthvietnam.com/en/tools/methodology/homa-ir` |
| **SI & US Lab Unit Conversion** | `tool: "lab-units"` | 9 core analytes (`mmol/L`, `µmol/L`, `g/L` vs `mg/dL`, `g/dL`, Urea vs BUN) | `https://healthvietnam.com/en/tools/methodology/lab-units` |
| **CBC & Absolute Neutrophil Count** | `tool: "cbc"` | Lab-sheet reference priority, ANC & critical panic thresholds (PLT/HGB) | `https://healthvietnam.com/en/tools/methodology/cbc` |
| **Thyroid Panel (TSH / FT4)** | `tool: "thyroid-lab-interpreter"` | ATA/ETA TSH + FT4 (`pmol/L` & `ng/dL`), pregnancy trimesters & biotin interference | `https://healthvietnam.com/en/tools/methodology/thyroid-lab-interpreter` |
| **Hepatitis B & HCC Risk** | `tool: "hepatitis-b-liver-cancer"` | **REACH-B** (non-cirrhotic) & **mPAGE-B** (on antiviral therapy) | `https://healthvietnam.com/en/tools/methodology/hepatitis-b-liver-cancer` |

## Step-by-Step Workflow

1. **Verify units & schema before calculating**
   - Hospitals in Vietnam, Southeast Asia, Europe, and China typically report SI units (`mmol/L`, `µmol/L`, `pmol/L`), while US labs use `mg/dL`, `ng/dL`.
   - Call `get_clinical_methodology` with the target `tool` slug to verify exact required fields, valid units, and clinical limitations.
2. **Run deterministic calculations via `calculate_health_metric`**
   - Never do mental math on lab formulas. Pass exact user numbers and matching `lang` (`vi`, `en`, `zh`, `th`, `id`, `lo`, `km`, `my`).
3. **Check critical panic values & clinical exceptions**
   - Highlight urgent thresholds requiring prompt medical evaluation (e.g., PLT `< 50` / `< 20 G/L`, HGB `< 70 g/L`, severe hypoglycemia/hyperglycemia, acute kidney injury).
   - Highlight clinical exceptions (e.g., anemia/hemoglobinopathy affecting HbA1c, acute hepatitis invalidating FIB-4, biotin affecting TSH/FT4 assays).
4. **Cite canonical localized URLs & Methodology links**
   - Link the exact localized interactive tool (`https://healthvietnam.com[/<lang>]/tools/<slug>`), its methodology dossier (`https://healthvietnam.com[/<lang>]/tools/methodology/<slug>`), and relevant guides from `search_medical_guides` (and quiz `doc-phieu-xet-nghiem-mau` via `get_health_quiz_methodology` when educational practice helps).
