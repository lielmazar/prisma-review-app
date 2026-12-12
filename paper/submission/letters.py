import sys
sys.argv = ["x"]
exec(open("build_docx.py").read().split('if __name__ == "__main__":')[0])
OUT = ".."
TITLE = ("Can a large language model run a reproducible systematic review on an open scholarly index? "
         "A pre-specified evaluation in machine learning for sustainable hydrocarbon fuels")

d = base_document()
for t in ["[PLACEHOLDER: date of submission]", "The Editor", "Renewable and Sustainable Energy Reviews", ""]:
    para(d, t)
para(d, "Dear Editor,")
for t in [
    f"Please consider our manuscript “{TITLE}” for publication in Renewable and Sustainable Energy Reviews. "
    "Article type: Research article. The paper has a substantial review element: Part B is a systematic, critical review of machine learning "
    "across the sustainable hydrocarbon fuel value chain.",
    "The paper asks whether a large language model, guided by a versioned PRISMA 2020 prompt, can run a whole systematic review on OpenAlex, "
    "an open scholarly index, and give a result another team can re-run. Part A tests the method against human labels that are locked and hashed "
    "before the prompt is developed: six search strategies, two model families and three repeats, scored on repeatability, recall and precision, "
    "agreement with human screeners and data extraction, and the limits of the index. Part B is the review the frozen pipeline produces: "
    "which machine learning methods are used at each stage from feedstock to fuel use, for which tasks, with what data and validation.",
    "We think the paper fits the journal for two reasons. Reviews of machine learning in fuels are numerous but mostly narrative and are rarely "
    "re-run; the journal's readers need to know whether such reviews can be done reproducibly and how far automated screening can be trusted. "
    "And the review itself covers the whole value chain under one pre-specified procedure, with every included record, decision and prompt released.",
    "Earlier work. A different study by the first author, “Machine learning in sustainable hydrocarbon fuel research: a systematic review”, "
    "was presented at the IASH 2026 conference (Toulouse, September 2026) [PLACEHOLDER: proceedings details, if published]. That study mapped "
    "the field with one language model on open-access abstracts. The present manuscript does not reuse that study's labels, text or figures: "
    "it uses a new protocol and new searches, a human reference set locked before any prompt was tuned, two model families, full texts and a new analysis.",
    "This manuscript has not been published and is not under consideration elsewhere. All authors approved the submission. "
    "The use of generative AI is declared in the manuscript, and so are the competing interests and funding. "
    "The data and code will be deposited with a DOI and linked from the article (research data option C).",
    "[PLACEHOLDER: suggested reviewers, optional: name, affiliation, e-mail, reason]",
    "Thank you for your consideration.",
]:
    para(d, t)
para(d, "Yours sincerely,")
para(d, "Liel Mazar, on behalf of the authors")
para(d, "[PLACEHOLDER: affiliation, postal address, e-mail]")
d.save(f"{OUT}/Cover letter.docx"); fix_fonts(f"{OUT}/Cover letter.docx")

d = base_document()
d.add_heading("Declaration of interests", level=1)
para(d, f"Manuscript: {TITLE}")
para(d, "☒ The authors declare that they have no known competing financial interests or personal relationships that could have appeared to influence the work reported in this paper.")
para(d, "☐ The authors declare the following financial interests/personal relationships which may be considered as potential competing interests:")
para(d, "[PLACEHOLDER: confirm the box above for every author. Elsevier asks that this file be generated with its Declaration of Interest tool "
        "(https://declarations.elsevier.com) and uploaded with the submission; replace this file with the tool's output.]", italic_all=True)
d.save(f"{OUT}/Declaration of competing interest.docx"); fix_fonts(f"{OUT}/Declaration of competing interest.docx")
print("ok")
