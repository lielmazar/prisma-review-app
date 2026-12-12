const pptxgen = require("pptxgenjs");
const pres = new pptxgen();
pres.defineLayout({ name: "FIG", width: 10, height: 6.6 });
pres.layout = "FIG";
pres.theme = { headFontFace: "Arial", bodyFontFace: "Arial" };
const K = { ink: "1B1F23", grey: "5B6B73", light: "EEF3F1", teal: "17796B", dark: "0E3B36", amber: "E2A33A", red: "C4553B", pale: "B9D9D0" };
function box(s, x, y, w, h, text, o = {}) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.06, fill: { color: o.fill || K.light }, line: { color: o.line || K.grey, width: o.lw || 0.75, dashType: o.dash || "solid" } });
  if (text) s.addText(text, { x, y, w, h, fontSize: o.size || 11, bold: o.bold, color: o.color || K.ink, align: o.align || "center", valign: "middle", isTextBox: true, margin: 4, fontFace: "Arial" });
}
function arrow(s, x1, y1, x2, y2, o = {}) {
  const x = Math.min(x1, x2), y = Math.min(y1, y2), w = Math.abs(x2 - x1), h = Math.abs(y2 - y1);
  s.addShape(pres.shapes.LINE, { x, y, w, h, flipH: x2 < x1, flipV: y2 < y1, line: { color: o.color || K.grey, width: o.width || 1, endArrowType: o.noHead ? undefined : "triangle" } });
}
function label(s, x, y, w, text, o = {}) {
  s.addText(text, { x, y, w, h: 0.22, fontSize: o.size || 9.5, color: o.color || K.grey, align: o.align || "left", isTextBox: true, margin: 0, italic: o.italic, fontFace: "Arial" });
}

// ---------------- Figure 1: study design
let s = pres.addSlide();
const vy = 0.35;
box(s, 0.2, vy, 2.05, 1.45, "OpenAlex\none snapshot\n2010–2026, English", { size: 11 });
box(s, 2.6, vy, 2.25, 1.45, "Six search strategies\nBoolean · keywords and topics\nsemantic · citation chaining\nLLM-written · broad filter", { size: 10.5 });
box(s, 5.2, vy, 2.35, 1.45, "LLM pipeline\nversioned PRISMA prompt\n2 model families × 3 repeats\nscreen → full text →\nextract → synthesise", { fill: K.teal, line: K.teal, color: "FFFFFF", size: 10.5 });
box(s, 7.9, vy, 1.9, 1.45, "Part B\nthe review: studies by\nstage, method, task\nand validation", { fill: K.amber, line: K.amber, size: 10.5 });
arrow(s, 2.25, vy + 0.72, 2.58, vy + 0.72); arrow(s, 4.85, vy + 0.72, 5.18, vy + 0.72); arrow(s, 7.55, vy + 0.72, 7.88, vy + 0.72);
const hy = 2.55;
box(s, 0.2, hy, 4.65, 3.7, "", { fill: "FFFFFF", line: K.teal, dash: "dash" });
s.addText("Human reference, locked before the prompt is developed", { x: 0.35, y: hy + 0.12, w: 4.4, h: 0.3, fontSize: 11, bold: true, color: K.dark, isTextBox: true, margin: 0, fontFace: "Arial" });
[["254", "candidate domain reviews, confirmed; split into seed and evaluation halves"],
 ["Known studies", "cited by the evaluation reviews, screened by two people"],
 ["1,000", "random records (test sample), two people"],
 ["200", "random records (development sample), the only data the prompt is developed on"],
 ["50", "included studies extracted by two people"]].forEach(([n, t], i) => {
  const y = hy + 0.5 + i * 0.55;
  s.addText(n, { x: 0.35, y, w: 1.25, h: 0.5, fontSize: n.length > 6 ? 10.5 : 15, bold: true, color: K.teal, isTextBox: true, margin: 0, valign: "middle", fontFace: "Arial" });
  s.addText(t, { x: 1.65, y, w: 3.1, h: 0.5, fontSize: 10, color: K.ink, isTextBox: true, margin: 0, valign: "middle", fontFace: "Arial" });
});
label(s, 0.35, hy + 3.3, 4.4, "Two people per record, blind, then reconciled; SHA-256 hash committed publicly", { italic: true, size: 9 });
box(s, 5.2, hy + 0.45, 2.35, 2.4, "Part A\nthe method test\n\nrepeatability\nrecall and precision\nagreement with humans\nlimits of the source", { fill: K.dark, line: K.dark, color: "FFFFFF", size: 10.5 });
arrow(s, 4.85, hy + 1.65, 5.18, hy + 1.65);
arrow(s, 6.375, vy + 1.45, 6.375, hy + 0.43);
box(s, 7.9, hy + 0.45, 1.9, 2.4, "Released\nprompt and label hashes (public repository); data and code (Zenodo)", { size: 10 });
arrow(s, 7.55, hy + 1.65, 7.88, hy + 1.65);

// ---------------- Figure 2: decision trees
s = pres.addSlide();
const qx = 0.25, qw = 3.6, ex = 4.15, ew = 1.4, bh = 0.42;
const Y = { Q1: 0.25, Q2: 0.85, Q3: 1.45, Q4: 2.25, Q5: 2.8, Q6: 3.35, Q7: 4.25, OUT: 5.15 };
s.addText("Eligibility", { x: qx, y: 0.0, w: 2, h: 0.25, fontSize: 11, bold: true, color: K.dark, isTextBox: true, margin: 0, fontFace: "Arial" });
[["Q1", "1  Primary study reporting an ML application with data?", "Not a primary study"], ["Q2", "2  Data-driven ML or AI model central?", "ML not central"],
 ["Q3", "3  Renewable, waste or captured-CO2 carbon source?", "Fossil carbon"]].forEach(([k, t, e]) => {
  box(s, qx + 0.35, Y[k], qw - 0.35, bh, t, { size: 9.5, align: "left" });
  box(s, ex, Y[k], ew, bh, e, { fill: K.red, line: K.red, color: "FFFFFF", bold: true, size: 9 });
  arrow(s, qx + qw, Y[k] + bh / 2, ex - 0.02, Y[k] + bh / 2, { color: K.red }); label(s, qx + qw + 0.03, Y[k] - 0.02, 0.3, "no", { color: K.red, size: 9 });
});
const mid = qx + 0.35 + (qw - 0.35) / 2;
arrow(s, mid, Y.Q1 + bh, mid, Y.Q2 - 0.02); arrow(s, mid, Y.Q2 + bh, mid, Y.Q3 - 0.02); arrow(s, mid, Y.Q3 + bh, mid, Y.Q4 - 0.02);
box(s, qx + 0.25, Y.Q4 - 0.12, qw - 0.15, 1.65, "", { fill: "FFFFFF", line: K.grey, dash: "dash" });
[["Q4", "4  Makes or studies an in-scope fuel?"], ["Q5", "5  Makes or studies an in-scope blend component?"], ["Q6", "6  In-scope precursor with a stated fuel destination?"]].forEach(([k, t]) => box(s, qx + 0.35, Y[k], qw - 0.35, bh, t, { size: 9.5, align: "left" }));
arrow(s, mid, Y.Q4 + bh, mid, Y.Q5 - 0.02); arrow(s, mid, Y.Q5 + bh, mid, Y.Q6 - 0.02);
box(s, ex, Y.Q6, ew, bh, "No in-scope product", { fill: K.red, line: K.red, color: "FFFFFF", bold: true, size: 9 });
arrow(s, qx + qw, Y.Q6 + bh / 2, ex - 0.02, Y.Q6 + bh / 2, { color: K.red }); label(s, qx + qw + 0.03, Y.Q6 - 0.2, 0.45, "all no", { color: K.red, size: 9 });
const bx = qx + 0.12;
["Q4", "Q5", "Q6"].forEach((k) => arrow(s, qx + 0.35, Y[k] + bh / 2, bx, Y[k] + bh / 2, { noHead: true, color: K.teal }));
arrow(s, bx, Y.Q4 + bh / 2, bx, Y.Q7 + bh / 2, { noHead: true, color: K.teal }); arrow(s, bx, Y.Q7 + bh / 2, qx + 0.33, Y.Q7 + bh / 2, { color: K.teal });
label(s, bx - 0.05, Y.Q7 - 0.3, 0.3, "yes", { color: K.teal, size: 9 });
arrow(s, mid, Y.Q6 + bh, mid, Y.Q7 - 0.02); label(s, mid + 0.06, Y.Q6 + bh + 0.12, 0.8, "unclear", { size: 9 });
box(s, qx + 0.35, Y.Q7, qw - 0.35, bh, "7  Mainly bio-alcohol production, or biogas for heat, power or the grid?", { size: 9.5, align: "left" });
box(s, ex, Y.Q7, ew, bh, "Alcohol or biogas production", { fill: K.red, line: K.red, color: "FFFFFF", bold: true, size: 9 });
arrow(s, qx + qw, Y.Q7 + bh / 2, ex - 0.02, Y.Q7 + bh / 2, { color: K.red }); label(s, qx + qw + 0.03, Y.Q7 - 0.02, 0.3, "yes", { color: K.red, size: 9 });
arrow(s, qx + 1.15, Y.Q7 + bh, qx + 1.15, Y.OUT - 0.02); arrow(s, qx + qw - 0.65, Y.Q7 + bh, qx + qw - 0.65, Y.OUT - 0.02);
box(s, qx + 0.35, Y.OUT, 1.6, 0.45, "Unsure: to full text", { fill: K.amber, line: K.amber, bold: true, size: 9 });
box(s, qx + qw - 1.3, Y.OUT, 1.3, 0.45, "Include", { fill: K.teal, line: K.teal, color: "FFFFFF", bold: true, size: 10 });
label(s, qx, 5.75, 5.4, "Unclear never ends the walk: a later certain exclusion still decides. Questions 4–6: the first yes ends the group.", { size: 9, italic: true });
// stage tree
const sx = 6.0, sw = 2.45, ox = 8.7, ow = 1.15, sh = 0.42;
s.addText("Primary value-chain stage", { x: sx, y: 0.0, w: 3.5, h: 0.25, fontSize: 11, bold: true, color: K.dark, isTextBox: true, margin: 0, fontFace: "Arial" });
const sq = [["1  Three or more stages, or bibliometric?", "Whole chain"], ["2  Main subject: the fuel in use (engines, emissions)?", "Use"],
            ["3  Main subject: fuel properties or design?", "Properties"], ["4  System level, or feedstock not tied to one route?", "System"],
            ["5  Final fuel made by a chemical route?", "Chemical"], ["6  Final fuel made by living organisms?", "Biochemical"]];
sq.forEach(([t, o], i) => {
  const y = 0.25 + i * 0.78;
  box(s, sx, y, sw, sh, t, { size: 9.5, align: "left" });
  box(s, ox, y, ow, sh, o, { fill: i < 4 ? K.teal : K.dark, line: i < 4 ? K.teal : K.dark, color: "FFFFFF", bold: true, size: 9 });
  arrow(s, sx + sw, y + sh / 2, ox - 0.02, y + sh / 2, { color: K.teal }); label(s, sx + sw + 0.03, y - 0.02, 0.3, "yes", { color: K.teal, size: 9 });
  if (i < 5) { arrow(s, sx + sw / 2, y + sh, sx + sw / 2, y + 0.76); label(s, sx + sw / 2 + 0.06, y + sh + 0.04, 0.3, "no", { size: 9 }); }
});
const ty = 0.25 + 6 * 0.78;
arrow(s, sx + sw / 2, 0.25 + 5 * 0.78 + sh, sx + sw / 2, ty + sh / 2, { noHead: true }); arrow(s, sx + sw / 2, ty + sh / 2, ox - 0.02, ty + sh / 2);
label(s, sx + sw / 2 + 0.06, 0.25 + 5 * 0.78 + sh + 0.04, 0.3, "no", { size: 9 });
box(s, ox, ty, ow, sh, "Thermo-chemical", { fill: K.dark, line: K.dark, color: "FFFFFF", bold: true, size: 9 });
// include → stage tree
arrow(s, qx + qw, Y.OUT + 0.22, 5.75, Y.OUT + 0.22, { noHead: true, color: K.teal });
arrow(s, 5.75, Y.OUT + 0.22, 5.75, 0.25 + sh / 2, { noHead: true, color: K.teal });
arrow(s, 5.75, 0.25 + sh / 2, sx - 0.02, 0.25 + sh / 2, { color: K.teal });
label(s, sx, 5.75, 3.9, "Production stages are set by the step that makes the final fuel.", { size: 9, italic: true });
pres.writeFile({ fileName: "figures.pptx" }).then(() => console.log("ok"));
