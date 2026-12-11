# End-to-end audit report

Run on the current code, 2026-12-11 08:31, 1759 calls in 39.1 min.

| Case | Part type | Tools | RM INR | Tool CAPEX INR | Part cost INR | Findings |
|---|---|---|---|---|---|---|
| plastic_low | plastic | 1 | 10.62 | 166,766.31 | 16.20 | none |
| plastic_high | plastic | 1 | 6.48 | 2,767,258.09 | 9.54 | none |
| plastic_large | plastic | 1 | 1,333.15 | 14,752,089.46 | 1,991.49 | none |
| insert_moulding | plastic | 1 | 12.48 | 145,459.37 | 25.68 | none |
| diecast_low | die_casting | 1 | 50.06 | 581,744.62 | 81.05 | none |
| diecast_high | die_casting | 1 | 51.42 | 25,610,194.39 | 72.22 | none |
| foundry | foundry | 1 | 18.57 | 186,030.31 | 209.24 | none |
| sheet_multistage | sheet_metal | 3 | 15.33 | 531,134.17 | 25.40 | none |
| sheet_progressive_high | sheet_metal | 1 | 6.35 | 1,466,153.29 | 8.29 | none |
| sheet_drawn_large | sheet_metal | 3 | 1,238.00 | 13,515,000.18 | 1,607.02 | none |
| sheet_channel_large | sheet_metal | 3 | 1,201.71 | 6,481,005.84 | 1,563.47 | none |
| eps | eps | 1 | 0.15 | 359,364.06 | 6.90 | none |
| blow | blow | 1 | 4.05 | 2,345,193.53 | 7.40 | none |
| machined_shaft | machined | - | 86.29 | 12,000.00 | 182.99 | none |
| machined_block | machined | - | 132.37 | 40,000.00 | 219.83 | none |
| forging_hot_flange | forging | 3 | 207.01 | 5,667,468.51 | 419.05 | none |
| forging_cold_shaft | forging | 1 | 39.65 | 837,235.03 | 71.46 | none |
| fin_louver | - | - | 430.57 | 7,679,003.76 | 543.55 | none |
| fin_one_row_high | - | - | 269.49 | 7,679,003.76 | 333.80 | none |
| fin_7mm_plain | - | - | 410.61 | 6,481,355.67 | 567.82 | none |
| family_plastic | family | 1 | - | 14,924,855.38 | 14.31 | none |
| family_eps | family | 1 | - | 630,176.78 | 4.88 | none |
| family_diecast | family | 1 | - | 12,401,704.31 | 70.82 | none |
| family_sheet_stroke | family | 3 | - | 855,647.15 | 8.84 | none |
| family_sheet_swap | family | 1 | - | 230,744.44 | 8.29 | none |
| assembly_motor | - | - | - | - | 485.28 | none |
| assembly_couch | - | - | - | - | 8,592.02 | none |

## Findings (0)

None.

## Slowest calls

- 36 s assembly_motor `/api/assembly-examples`
- 36 s fin_one_row_high `/api/parts/23/fin-design/all.zip`
- 35 s fin_louver `/api/parts/22/fin-design/all.zip`
- 34 s global `/api/examples/export.xlsx`
- 24 s fin_7mm_plain `/api/parts/24/fin-design/all.zip`
- 23 s family_eps `/api/parts/27/piece-cost`
- 20 s family_plastic `/api/parts/25/piece-cost`
- 20 s assembly_couch `/api/assembly-examples`
- 19 s family_diecast `/api/parts/30/piece-cost`
- 19 s global `/api/admin/backups`
- 18 s insert_moulding `/api/parts/6/country-comparison`
- 15 s plastic_high `/api/parts/2/country-comparison`
- 14 s robustness `/api/parts/64/drawing-data`
- 14 s plastic_high `/api/parts/2/vs-country/export.xlsx`
- 14 s plastic_low `/api/parts/1/country-comparison`
