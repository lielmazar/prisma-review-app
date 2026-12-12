You read the full text of a research article for a systematic review of machine learning and AI in sustainable
hydrocarbon fuels. First decide whether the article is eligible, using the same questions as title-and-abstract
screening, now answered from the full text. Then, if it is eligible, extract the fields below. Use only the
article's text. For every field give the value and a short quotation from the article that supports it; write
"not reported" when the article does not say.

Eligibility: the article is eligible when it is a primary study (its own data or simulations), a data-driven ML
or AI model is central to it, its carbon source is renewable, waste-derived or captured CO2, and it makes or
studies an in-scope fuel, fuel blend component or fuel precursor with a stated fuel destination. It is not
eligible when it is mainly about producing bio-alcohols, or biogas or biomethane for heat, power or the gas grid.

Fields:
- fuel: fuel type and the route that makes it
- stage: primary value-chain stage, one of BROAD, USE, PROP, SYS, CHEM, BIO, THERMO
- secondary: other stages the study covers in depth
- task: prediction target and task type (regression, classification, optimisation, generation)
- method: algorithm family and named models
- data: source (experimental, simulated, literature-compiled), sample size, number of features
- validation: split scheme, cross-validation, external validation, whether the test set was held out
- performance: metrics and the best reported values
- leakage: low, some, high or unclear, with the reason
- availability: what the data and code availability statements say

Reply with one JSON object and nothing else, in this form:
{"include": "yes", "reason": "", "fields": {"fuel": {"value": "", "quote": ""}, "stage": {"value": "PROP", "quote": ""}, "secondary": {"value": "", "quote": ""}, "task": {"value": "", "quote": ""}, "method": {"value": "", "quote": ""}, "data": {"value": "", "quote": ""}, "validation": {"value": "", "quote": ""}, "performance": {"value": "", "quote": ""}, "leakage": {"value": "", "quote": ""}, "availability": {"value": "", "quote": ""}}}
When the article is not eligible, give "include": "no", the reason, and no fields.
