"""Generates a SYNTHETIC demo dataset (not real patient data) with deliberate data-quality problems,
so the inspection / cleaning workflow can be demonstrated.  Run: python sample_data/make_sample.py"""
import numpy as np, pandas as pd
rng = np.random.default_rng(42)
n = 240
age = rng.normal(52, 13, n).round().clip(18, 90)
sex = rng.choice(["Male", "Female"], n)
bmi = (rng.normal(26.5, 4.2, n) + 0.03 * (age - 50)).round(1)
smoker = rng.choice(["Yes", "No"], n, p=[0.3, 0.7])
sbp = (112 + 0.45 * (age - 50) + 0.9 * (bmi - 26) + 5 * (smoker == "Yes") + rng.normal(0, 11, n)).round()
hba1c = (5.4 + 0.02 * (bmi - 26) + 0.008 * (age - 50) + rng.normal(0, 0.6, n)).round(1).clip(4, 13)
logit = -2.3 + 0.06 * (bmi - 26) + 0.025 * (age - 50) + 0.5 * (smoker == "Yes")
diabetes = np.where(rng.random(n) < 1 / (1 + np.exp(-logit)), "Yes", "No")
hba1c = np.where(diabetes == "Yes", hba1c + rng.normal(1.6, 0.7, n), hba1c).round(1)
group = rng.choice(["Control", "Diet", "Exercise"], n)
sbp = sbp - np.where(group == "Diet", 4, 0) - np.where(group == "Exercise", 7, 0)
df = pd.DataFrame({"patient_id": np.arange(1, n + 1), "age": age, "sex": sex, "bmi": bmi, "smoker": smoker,
                   "sbp": sbp, "hba1c": hba1c, "diabetes": diabetes, "intervention_group": group})
# ---- deliberate data-quality problems ----
df.loc[[5, 17, 40], "sex"] = ["male", "FEMALE ", "Male "]       # inconsistent coding / whitespace
df.loc[[11, 77], "age"] = [250, -4]                               # impossible values
df.loc[[23, 90, 150], "bmi"] = np.nan                             # missing
df.loc[[31, 66], "sbp"] = 999                                     # missing-value code
df.loc[[8, 120], "hba1c"] = np.nan
df = pd.concat([df, df.iloc[[3, 60]]], ignore_index=True)         # exact duplicate rows
df.to_csv("sample_data/demo_cross_sectional_diabetes.csv", index=False)
print(df.shape)
