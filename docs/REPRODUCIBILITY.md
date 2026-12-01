# Reproducibility and evidence

## Environment

- Python 3.10+ for the standard-library offline detector, localization replay and unit tests.
- A licensed Windows installation of Vector CANoe for native CAPL compilation and simulation. Existing screenshots record CANoe 19.2.76 Build 76; a cross-version compatibility guarantee is not established.
- Optional archived readers/guide-generation scripts may need additional dependencies; they are not required for the core quick start.

## Tests

Run from the repository root:

```sh
python3 -m unittest discover -s ECU_Detector/tests -v
python3 -c "import runpy; m=runpy.run_path('Results/Localization_Method_Comparison/compare_methods.py'); m['unit_checks']()"
```

The first suite exercises counter wrap, timing, ranges, capture coverage and BLF parsing. The second invokes the existing method-comparison logic checks without replacing the archived recorded metrics.

## Re-run the recorded comparison

`Results/Localization_Method_Comparison/compare_methods.py` derives the repository root from its own path and reads the repository's localization recording. It writes comparison outputs beside the script. To preserve the archived outputs, use a disposable clone/copy, then run:

```sh
python3 Results/Localization_Method_Comparison/compare_methods.py
```

Review `Comparison_Summary.json`, `comparison_metrics.csv`, `per_case_comparison.csv`, per-observation decisions and state transitions. Scoring excludes a fixed 0.5 s guard after case boundaries. The short and long localization captures share an exact prefix and must not count as separate trials. Identify recordings by content/schema and provenance, because historical filenames can be misleading.

## File integrity

`docs/FILE_CHECKSUMS.json` records SHA-256 hashes for copied project files before repository documentation was added. Source-era hash manifests are retained as historical records and may contain old absolute paths; they are not promises that the reorganized repository preserves the original host's directory names.

## Evidence categories

- **Recorded:** CANoe BLF files and actual screenshots/video captures, interpreted through the recorded-run reviews.
- **Synthetic / host:** explicitly labelled `SYNTHETIC` files, software models and logic checks. They do not prove native CANoe routing or compilation.
- **Prospective:** proposed independent repetitions, hardware profiling and the valid-provenance 20 → 25 km/h mismatch. Exclude these from measured result counts.

Project-authored documents and older setup instructions are retained for traceability. The current README summarizes the later recorded evidence and explicitly preserves its limitations.
