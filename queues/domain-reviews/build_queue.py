"""Builds queue.json for the domain-review screening queue: the eligibility tree (v2), the stage tree,
and the in-scope lists each question refers to. Run: python queues/domain-reviews/build_queue.py

The lists are the single source for the human guide, the AI rater manual served over MCP and the
protocol. Sources are named so that every item can be traced; versions as of December 2026.
"""
import json
import os

RED = "RED II, Directive (EU) 2018/2001 as amended by (EU) 2023/2413"
ANNEX_IX = "RED Annex IX as amended by Delegated Directive (EU) 2024/1405"

LISTS = {
    "FS": {
        "title": "Renewable, waste or captured-carbon sources",
        "used_by": ["Q3"],
        "intro": "The carbon in the fuel comes from one of these sources. Answer Yes when the review names one, "
                 "or names a fuel that by definition comes from one (biodiesel, bio-oil, HVO, bio-jet, e-fuel).",
        "items": [
            {"code": "FS0", "name": "Source not named, but implied by a fuel that is non-fossil by definition",
             "examples": "biodiesel, bio-oil, HVO, bio-jet, e-fuels named without their feedstock", "source": "-"},
            {"code": "FS1", "name": "Lignocellulosic biomass and agricultural or forestry residues",
             "examples": "straw, bagasse, corn stover and cobs, husks, nut shells, bark, sawdust, wood residues, lignin, "
                         "miscanthus, switchgrass", "source": f"{ANNEX_IX}, Part A (e), (j)-(q); US RFS cellulosic"},
            {"code": "FS2", "name": "Waste and residual oils and fats",
             "examples": "used cooking oil, animal fats, tall oil and tall oil pitch, palm oil mill effluent, crude glycerine, "
                         "fusel oils, raw methanol from kraft pulping", "source": f"{ANNEX_IX}, Part A (g)-(i), (r), (s); Part B (a), (b)"},
            {"code": "FS3", "name": "Biogenic wastes",
             "examples": "biomass fraction of municipal and industrial waste, food and household biowaste, sewage sludge, "
                         "manure, wastewater", "source": f"{ANNEX_IX}, Part A (b)-(d), (f); Part B (d)"},
            {"code": "FS4", "name": "Algae, cyanobacteria and oleaginous microorganisms",
             "examples": "microalgae, macroalgae, cyanobacteria, oleaginous yeasts and fungi", "source": f"{ANNEX_IX}, Part A (a), (v)"},
            {"code": "FS5", "name": "Non-food energy crops, intermediate crops and crops on degraded land",
             "examples": "jatropha, camelina, carinata, pongamia, castor, cover crops", "source": f"{ANNEX_IX}, Part A (t), (u); Part B (e), (f)"},
            {"code": "FS6", "name": "Food and feed crops (in scope; flag food-feed)",
             "examples": "sugarcane, corn, wheat, sugar beet; soybean, rapeseed, palm and sunflower oils",
             "source": f"{RED}, Art. 26 (cap on food and feed crops); ICAO CORSIA default life-cycle values"},
            {"code": "FS7", "name": "CO2 captured from air or biogenic sources, with renewable hydrogen (e-fuels)",
             "examples": "direct air capture, CO2 from fermentation or biomass combustion, power-to-liquid",
             "source": f"{RED}, renewable fuels of non-biological origin; Delegated Regulation (EU) 2023/1185"},
            {"code": "FS8", "name": "Non-renewable wastes (in scope; flag recycled-carbon)",
             "examples": "waste plastics, end-of-life tyres, industrial waste gases such as steel-mill gas",
             "source": f"{RED}, recycled carbon fuels"},
            {"code": "FS9", "name": "Fossil CO2 from industrial point sources, with renewable hydrogen (in scope; flag fossil-CO2)",
             "examples": "CO2 captured at cement, steel or chemical plants",
             "source": "Delegated Regulation (EU) 2023/1185 (eligible until 2036 or 2041)"},
        ],
        "out": ["crude oil, coal, natural gas, oil sands or shale as the only carbon source",
                "coal-to-liquids and gas-to-liquids Fischer-Tropsch fuels",
                "fossil 'lower carbon aviation fuels' (CORSIA)"],
        "borderline": [
            "Feedstock not named, but the fuel is by definition non-fossil (biodiesel, bio-oil, HVO, bio-jet, e-fuel): answer Yes.",
            "Engine or combustion reviews: answer Yes only if the abstract names sustainable, renewable, bio- or alternative "
            "fuels; a general engine or combustion review that names none is No.",
            "Blends of fossil and renewable fuels: Yes if the renewable component is a subject of the review.",
            "Co-processing of bio-feeds in fossil refineries: Yes (flag co-processing).",
            "A review of fuels in general that covers fossil and renewable fuels: Yes only if renewable fuels are a main part.",
        ],
    },
    "F": {
        "title": "In-scope fuels",
        "used_by": ["Q4"],
        "intro": "Liquid or gaseous fuels made from the sources in list FS. Answer Yes when the conversion route the review "
                 "covers makes one of these, or when the review studies one of these (its properties, use or supply).",
        "items": [
            {"code": "F1", "name": "Sustainable aviation fuel and synthetic kerosene",
             "examples": "bio-jet, HEFA-SPK, FT-SPK, ATJ-SPK, SIP, CHJ, FT-SKA, ATJ-SKA, HC-HEFA",
             "source": "ASTM D7566 Annexes A1-A8; ASTM D1655"},
            {"code": "F2", "name": "Renewable diesel and paraffinic diesel",
             "examples": "HVO, green diesel, hydrotreated esters and fatty acids diesel", "source": "EN 15940"},
            {"code": "F3", "name": "Biodiesel (FAME or FAEE) used as a fuel",
             "examples": "B100, B20, B7", "source": "EN 14214; ASTM D6751; ASTM D7467"},
            {"code": "F4", "name": "Renewable gasoline and naphtha",
             "examples": "bio-gasoline, renewable naphtha, gasoline from upgraded bio-oil or methanol-to-gasoline",
             "source": "EN 228:2025 (renewable and recycled carbon components)"},
            {"code": "F5", "name": "Synthetic fuels from CO2 and hydrogen (e-fuels)",
             "examples": "e-kerosene, e-diesel, e-gasoline, e-methanol",
             "source": f"{RED}, renewable fuels of non-biological origin"},
            {"code": "F6", "name": "Renewable gaseous fuels used in engines",
             "examples": "bio-LNG, bio-CNG, e-methane, renewable propane (bio-LPG), renewable DME; biogas in dual-fuel engines",
             "source": "US RFS (renewable CNG and LNG); biogas for heat, power or the grid is excluded by list X"},
            {"code": "F7", "name": "Marine and other renewable liquid fuels",
             "examples": "bio-methanol for ships, biocrude or bio-oil marine blends, renewable fuel oil",
             "source": "IMO and EU FuelEU Maritime fuel categories"},
            {"code": "F8", "name": "Liquid biofuels in general",
             "examples": "reviews of 'biofuels', 'advanced biofuels' or 'alternative fuels' in which items F1-F7 are a main part",
             "source": f"{RED}, definitions of biofuels and advanced biofuels"},
        ],
        "out": ["hydrogen or ammonia as the end fuel", "electricity or heat", "solid fuels: biochar, hydrochar, pellets, "
                "briquettes, torrefied biomass, charcoal", "fossil fuels without a renewable component"],
        "borderline": [
            "Pellets or torrefied biomass only as pretreatment before a liquid or gas route: answer from the final product.",
            "Hydrogen as a reagent for making an in-scope fuel (HEFA, power-to-liquid, CO2 hydrogenation): the fuel is the "
            "product, so answer from the fuel.",
        ],
    },
    "B": {
        "title": "In-scope fuel blend components",
        "used_by": ["Q5"],
        "intro": "Molecules or streams that the review treats as going into a finished fuel: blend formulation, blend "
                 "properties, engine tests of blends, or production framed for blending.",
        "items": [
            {"code": "B1", "name": "Ethanol for blending", "examples": "E5, E10, E85", "source": "EN 15376; ASTM D4806; EN 228 (10% v/v in E10)"},
            {"code": "B2", "name": "Butanols for blending", "examples": "1-butanol, 2-butanol, isobutanol", "source": "ASTM D7862 (1-12.5% v/v)"},
            {"code": "B3", "name": "Methanol for blending", "examples": "M3 gasoline, methanol-diesel", "source": "EN 228 (3% v/v)"},
            {"code": "B4", "name": "Bio-ethers", "examples": "ETBE, TAEE, bio-MTBE", "source": "EN 228 (within the oxygen limit)"},
            {"code": "B5", "name": "Dimethyl ether (DME) as a blend", "examples": "DME-LPG, DME-diesel", "source": "ISO 16861"},
            {"code": "B6", "name": "Oxymethylene ethers (OME)", "examples": "OME3-5 in diesel", "source": "DIN/TS 51699"},
            {"code": "B7", "name": "FAME or FAEE in diesel blends", "examples": "B5, B7, B20", "source": "EN 590 (7% v/v); ASTM D975 (5%); ASTM D7467 (6-20%)"},
            {"code": "B8", "name": "Levulinate esters (no blend standard; flag non-standard)", "examples": "ethyl levulinate, butyl levulinate", "source": "-"},
            {"code": "B9", "name": "Furanic fuel components (no blend standard; flag non-standard)", "examples": "2,5-dimethylfuran, 2-methylfuran", "source": "-"},
            {"code": "B10", "name": "Other oxygenated fuel additives proposed as blendstocks (flag non-standard)",
             "examples": "glycerol ethers, diethyl ether, higher alcohols as diesel additives", "source": "-"},
            {"code": "B11", "name": "Synthetic or renewable hydrocarbon blendstocks", "examples": "SPK, renewable naphtha, HVO in fossil diesel",
             "source": "ASTM D7566 (10-50% by annex); EN 15940"},
        ],
        "out": ["the same molecules made or used as chemicals, solvents or materials, not as fuel components"],
        "borderline": ["Producing bio-alcohols by fermentation without studying them in fuels is excluded at Q7 (list X)."],
    },
    "P": {
        "title": "In-scope fuel precursors",
        "used_by": ["Q6"],
        "intro": "Intermediates that the title or abstract says are destined for an in-scope fuel. The fuel destination must "
                 "be stated; the same intermediate framed for chemicals or materials is out of scope.",
        "items": [
            {"code": "P1", "name": "Bio-oil or pyrolysis oil for upgrading", "examples": "from biomass, plastics or tyres", "source": "ICAO SAF conversion processes (pathways under evaluation)"},
            {"code": "P2", "name": "Biocrude from hydrothermal liquefaction", "examples": "algal or sludge biocrude", "source": "IEA Bioenergy Task 39"},
            {"code": "P3", "name": "Syngas for fuel synthesis", "examples": "producer gas from gasification, or biogas reformed to syngas, for Fischer-Tropsch, methanol, DME or gas fermentation to fuels", "source": "ASTM D7566 Annex A1"},
            {"code": "P4", "name": "Lipids and fatty acids for biodiesel or hydroprocessed fuels", "examples": "microbial, algal or waste lipids", "source": "ASTM D7566 Annex A2"},
            {"code": "P5", "name": "Sugars and hydrolysates for fuel production", "examples": "only when the stated end use is fuel", "source": "ASTM D7566 Annex A3"},
            {"code": "P6", "name": "Alcohols as jet or diesel precursors", "examples": "ethanol or isobutanol to jet (alcohol-to-jet)", "source": "ASTM D7566 Annexes A5, A8"},
            {"code": "P7", "name": "Fischer-Tropsch wax or syncrude", "examples": "", "source": "ASTM D7566 Annexes A1, A4"},
            {"code": "P8", "name": "Methanol or DME as an intermediate to fuels", "examples": "methanol-to-gasoline, methanol-to-jet", "source": "ICAO SAF conversion processes"},
            {"code": "P9", "name": "Intermediate oils for refinery co-processing", "examples": "tall oil, plastic pyrolysis oil, lipids co-processed with fossil feeds", "source": "ASTM D1655 Annex A1"},
            {"code": "P10", "name": "Other intermediates upgraded to fuel-range hydrocarbons", "examples": "furanics or lignin oils to jet-range cycloalkanes", "source": "-"},
        ],
        "out": ["platform chemicals or materials: levulinic acid for resins, sugars for bioplastics, syngas for ammonia, lignin for materials",
                "hydrogen as the product"],
        "borderline": ["Biorefinery reviews with several products: Yes only if fuels are a main product, not a side mention."],
    },
    "R": {
        "title": "Conversion routes (guidance for Q4-Q6 and the stage tree)",
        "used_by": ["Q4", "Q5", "Q6", "S5", "S6"],
        "intro": "Routes that make the products in lists F, B and P. Each belongs to one production family, which the stage "
                 "tree uses: chemical (CHEM), biochemical (BIO) or thermochemical (THERMO).",
        "items": [
            {"code": "R-FAME", "name": "Transesterification or esterification of lipids (any catalyst, lipase included)", "family": "CHEM", "examples": "", "source": "EN 14214; ASTM D6751"},
            {"code": "R-ETHER", "name": "Etherification to fuel ethers", "family": "CHEM", "examples": "ETBE, OME, glycerol ethers", "source": "EN 228"},
            {"code": "R-LEV", "name": "Synthesis of levulinate esters and furanic fuels", "family": "CHEM", "examples": "", "source": "-"},
            {"code": "R-FERM", "name": "Fermentation in which organisms make the fuel", "family": "BIO", "examples": "alcohols (limited by list X), farnesene (SIP), microbial hydrocarbons", "source": "ASTM D7566 Annex A3"},
            {"code": "R-MICRO", "name": "Microbial or algal fuel synthesis in vivo", "family": "BIO", "examples": "engineered strains secreting alkanes", "source": "-"},
            {"code": "R-AD", "name": "Anaerobic digestion", "family": "BIO", "examples": "biogas for heat, power or the grid is excluded by list X", "source": "US RFS D5 (renewable CNG and LNG)"},
            {"code": "R-PYR", "name": "Pyrolysis and co-pyrolysis with upgrading", "family": "THERMO", "examples": "fast, catalytic, hydropyrolysis", "source": "ICAO SAF conversion processes"},
            {"code": "R-HTL", "name": "Hydrothermal liquefaction with upgrading", "family": "THERMO", "examples": "", "source": "IEA Bioenergy Task 39"},
            {"code": "R-GAS", "name": "Gasification", "family": "THERMO", "examples": "to syngas for fuel synthesis", "source": "ASTM D7566 Annex A1"},
            {"code": "R-FT", "name": "Fischer-Tropsch synthesis", "family": "THERMO", "examples": "FT-SPK, FT-SKA, FT diesel", "source": "ASTM D7566 Annexes A1, A4"},
            {"code": "R-HEFA", "name": "Hydroprocessing of lipids", "family": "THERMO", "examples": "HEFA-SPK, HVO, HC-HEFA", "source": "ASTM D7566 Annexes A2, A7; EN 15940"},
            {"code": "R-CHJ", "name": "Catalytic hydrothermolysis", "family": "THERMO", "examples": "", "source": "ASTM D7566 Annex A6"},
            {"code": "R-ATJ", "name": "Alcohol-to-jet (dehydration, oligomerisation, hydrogenation)", "family": "THERMO", "examples": "", "source": "ASTM D7566 Annexes A5, A8"},
            {"code": "R-MTX", "name": "Methanol-to-gasoline or methanol-to-jet", "family": "THERMO", "examples": "", "source": "ICAO SAF conversion processes"},
            {"code": "R-CO2H", "name": "CO2 hydrogenation to methanol, DME or hydrocarbons", "family": "THERMO", "examples": "", "source": "Delegated Regulation (EU) 2023/1185"},
            {"code": "R-PTL", "name": "Power-to-liquid (electrolysis with reverse water-gas shift, FT or methanol)", "family": "THERMO", "examples": "", "source": f"{RED}, RFNBO"},
            {"code": "R-UPG", "name": "Upgrading of bio-oil or biocrude", "family": "THERMO", "examples": "hydrotreating, hydrodeoxygenation, cracking", "source": "-"},
            {"code": "R-COPROC", "name": "Co-processing of bio-feeds in fossil refineries", "family": "THERMO", "examples": "flag co-processing", "source": "ASTM D1655 Annex A1 (up to 5%)"},
        ],
        "out": ["routes whose only product is heat, power, hydrogen, chemicals or materials"],
        "borderline": [],
    },
    "X": {
        "title": "Excluded production topics",
        "used_by": ["Q7"],
        "intro": "Answer Yes when the review is mainly about one of these. Answer No when the alcohol is studied as a fuel blend "
                 "component, in engines or as a precursor to an in-scope fuel; and when the biogas or biomethane is upgraded or "
                 "liquefied for transport (bio-CNG, bio-LNG), used in engines, or reformed to syngas for fuel synthesis "
                 "(Fischer-Tropsch, methanol). Biogas is the product of anaerobic digestion; producer gas or syngas from gasification "
                 "is not biogas (list P, item P3).",
        "items": [
            {"code": "X1", "name": "Producing bio-alcohols by fermentation",
             "examples": "pretreatment, hydrolysis and fermentation to ethanol or butanol, with no study of the alcohol in fuels or as a jet precursor",
             "source": "Review scope rule"},
            {"code": "X2", "name": "Producing biogas or biomethane for heat, power or the gas grid",
             "examples": "anaerobic digestion and biogas yield prediction, upgrading for grid injection, combined heat and power, "
                         "when no transport-fuel, engine or fuel-synthesis use is named", "source": "Review scope rule"},
        ],
        "out": [], "borderline": [],
    },
}

STAGES = ["BROAD", "USE", "PROP", "SYS", "CHEM", "BIO", "THERMO"]
STAGE_LABELS = {
    "BROAD": "Whole chain or bibliometric", "USE": "Engines, combustion, emissions",
    "PROP": "Fuel properties and design", "SYS": "Supply chain, LCA, techno-economics, feedstock supply",
    "CHEM": "Chemical (esters and ethers)", "BIO": "Biochemical", "THERMO": "Thermochemical",
}
FLAGS = ["food-feed", "high-ILUC", "recycled-carbon", "fossil-CO2", "co-processing", "non-standard"]

TREE = {
    "version": "2",
    "inclusion": [
        {"id": "Q1", "q": "Is the record a review?",
         "help": "Narrative, critical, systematic, scoping or mini review; meta-analysis; bibliometric or scientometric study; "
                 "book chapter that reviews a literature. Not: primary research article, thesis, editorial, slides, erratum.",
         "exclude_on": "no", "reason": "EX-TYPE: not a review"},
        {"id": "Q2", "q": "Is machine learning or AI central to the review?",
         "help": "A large part of the review is about data-driven ML or AI models: supervised or unsupervised learning, neural "
                 "networks and deep learning, Gaussian processes, tree ensembles, reinforcement learning, language models, or "
                 "digital twins built on them. Metaheuristic optimisers (GA, PSO) count only when coupled with such a model. Not: "
                 "ML named in passing, in one short section or as a future direction; response-surface methodology, regression "
                 "or mechanistic models alone.",
         "exclude_on": "no", "reason": "EX-AI: ML/AI not central"},
        {"id": "Q3", "q": "Is the carbon source renewable, waste-derived or captured CO2?",
         "help": "See list FS. Give the codes that apply.", "list": "FS",
         "exclude_on": "no", "reason": "EX-FOSSIL: no renewable, waste or captured-carbon source"},
        {"group": "PRODUCT", "reason": "EX-PRODUCT: no in-scope fuel, blend component or precursor", "questions": [
            {"id": "Q4", "q": "Does the conversion route covered make an in-scope fuel, or does the review study one?",
             "help": "See list F, and list R for routes. For reviews of properties, use or supply, answer from the fuel studied.",
             "list": "F"},
            {"id": "Q5", "q": "Does the conversion route covered make an in-scope fuel blend component, or does the review study one?",
             "help": "See list B.", "list": "B"},
            {"id": "Q6", "q": "Does the conversion route covered make an in-scope fuel precursor with a stated fuel destination?",
             "help": "See list P. The title or abstract must name the fuel destination.", "list": "P"},
        ]},
        {"id": "Q7", "q": "Is the review mainly about producing bio-alcohols, or biogas or biomethane for heat, power or the gas grid?",
         "help": "See list X.", "list": "X",
         "exclude_on": "yes", "reason": "EX-ALCGAS: bio-alcohol, biogas or biomethane production"},
    ],
    "stage": [
        {"id": "S1", "q": "Does it span three or more stages with no main one, or map the field bibliometrically?",
         "help": "Whole value chain or broad overview of biofuels; bibliometric or scientometric maps.", "yes": "BROAD"},
        {"id": "S2", "q": "Is its main subject the fuel in use: engines, combustion, emissions?",
         "help": "Engine performance and emissions with in-scope fuels or blends, combustion modelling and kinetics, sprays, ignition.",
         "yes": "USE"},
        {"id": "S3", "q": "Is its main subject fuel properties, composition or design?",
         "help": "Property prediction (cetane, octane, viscosity, density, heating value, cold flow, stability), composition analysis, "
                 "quality control, blend formulation, inverse fuel design.", "yes": "PROP"},
        {"id": "S4", "q": "Is its main subject system-level, or feedstock not tied to one route?",
         "help": "Supply chain, logistics, siting, life-cycle assessment, techno-economics, policy and market; crop yield, biomass "
                 "availability and mapping, or cultivation (list FS) when the review does not commit to one route.", "yes": "SYS"},
        {"id": "S5", "q": "Is the final fuel made by a chemical route (list R, family CHEM)?",
         "help": "Decide by the step that makes the final fuel: transesterification or esterification (any catalyst, lipase "
                 "included), etherification, levulinates and furanics. Feedstock grown for this route belongs here.", "yes": "CHEM"},
        {"id": "S6", "q": "Is the final fuel made by living organisms (list R, family BIO)?",
         "help": "Organisms make the fuel itself. No means thermochemical (list R, family THERMO): pyrolysis, gasification, "
                 "hydrothermal liquefaction, upgrading, hydroprocessing, Fischer-Tropsch, alcohol-to-jet, CO2 hydrogenation, "
                 "power-to-liquid, co-processing.", "yes": "BIO", "no": "THERMO"},
    ],
}

QUEUE = {
    "title": "Domain reviews: confirm scope (round 1)",
    "description": "254 candidate reviews in random order. Answer the eligibility tree for each; for an included review the "
                   "stage tree then gives its primary value-chain stage. Tag any other stage it covers in depth.",
    "options": [{"value": "include", "label": "Include", "key": "i"},
                {"value": "exclude", "label": "Exclude", "key": "e"},
                {"value": "unsure", "label": "Unsure", "key": "u"}],
    "fields": {
        "primary": {"type": "single", "label": "Primary stage", "help": "set by the stage tree",
                    "options": STAGES, "labels": STAGE_LABELS, "required_when": "include"},
        "stage": {"type": "multi", "label": "Other stages covered",
                  "help": "stages besides the primary that the review covers in depth", "options": STAGES, "labels": STAGE_LABELS},
        "flags": {"type": "multi", "label": "Flags", "help": "optional notes on contested sources or products",
                  "options": FLAGS, "labels": {f: f for f in FLAGS}},
    },
    "tree_field": "primary",
    "tree": TREE,
    "lists": LISTS,
    "reviewers_required": 2,
    "ai_raters": True,
    "order_key": 1,
    "created": "2026-12-12",
    "revised": "2026-12-12: eligibility tree v2 with in-scope lists; X2 narrowed to biogas or biomethane for heat, power or the gas grid",
}

if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "queue.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(QUEUE, f, ensure_ascii=False, indent=1)
    print("wrote", out)
