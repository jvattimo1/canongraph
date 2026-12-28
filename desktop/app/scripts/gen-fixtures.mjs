// Deterministic mock memory for the browser dev mode: `npm run fixtures` → src/mocks/*.json.
//
// A fictional tech-diligence memory ("Project Beacon": Halvard Capital looking at Northwind
// Mobility). Everything is DERIVED from one fact list, so documents, search mentions, evidence
// spans and proposals agree with each other the way the real engine's would: a sentence in a
// document is generated FROM a fact, its character span is recorded as that fact's evidence, and
// the document's links are exactly the entities its sentences name.
//
// Every name here is invented. No real person or company is described.

import { writeFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "src", "mocks");
mkdirSync(OUT, { recursive: true });

// ---- seeded PRNG -----------------------------------------------------------------------------
let seed = 0x5eed1234;
function rnd() {
  seed |= 0;
  seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const pick = (arr) => arr[Math.floor(rnd() * arr.length)];
const shuffle = (arr) => {
  const a = arr.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(rnd() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
};
const hex = (n) => {
  let s = "";
  for (let i = 0; i < n; i++) s += Math.floor(rnd() * 16).toString(16);
  return s;
};

// ---- entities ----------------------------------------------------------------------------------
const E = [];
const byName = new Map();
function ent(type, name, props = {}) {
  const id = `e_${type.slice(0, 3)}_${hex(10)}`;
  const e = { id, type, name, props: { name, ...props } };
  E.push(e);
  byName.set(name, e);
  return e;
}

// organizations (26)
const target = ent("organization", "Northwind Mobility", { industry: "Parking technology", founded: "2014", hq: "Chicago" });
const buyer = ent("organization", "Halvard Capital", { industry: "Private equity", aum: "$6.4B" });
const competitors = [
  ent("organization", "Parkline Systems", { industry: "Parking technology" }),
  ent("organization", "CurbCo", { industry: "Curb management" }),
  ent("organization", "Metermind", { industry: "Smart meters" }),
];
const customers = [
  ["City of Aldermoor", "Municipal"],
  ["Brightwater Airports", "Aviation"],
  ["Oakhaven University", "Higher education"],
  ["Crestline Health", "Healthcare"],
  ["Sable Retail Group", "Retail"],
  ["Harborview Stadium", "Venues"],
  ["Linden Transit Authority", "Transit"],
  ["Pinecrest Mall Partners", "Retail real estate"],
  ["Redfern County", "Municipal"],
  ["Tidewater Medical", "Healthcare"],
].map(([n, seg]) => ent("organization", n, { segment: seg }));
const vendors = [
  ["Stratus Cloud", "Cloud hosting"],
  ["Kestrel Payments", "Payment processor"],
  ["Lumen Telematics", "Camera hardware"],
  ["Tessellate Security", "Security assessor"],
  ["Forge & Vale LLP", "Legal counsel"],
  ["Corbel Advisory", "Sell-side banker"],
  ["Meridian Bank", "Lender"],
  ["Quarry Analytics", "Data warehouse"],
  ["Ostrander Group", "Commercial diligence"],
  ["Birchway Insurance", "Cyber insurer"],
].map(([n, role]) => ent("organization", n, { role }));

// people (34)
const PEOPLE = [
  ["Marcus Oyelaran", "Chief Executive Officer", target],
  ["Dana Whitfield", "Chief Financial Officer", target],
  ["Priya Raman", "Chief Technology Officer", target],
  ["Tomas Lindqvist", "VP Engineering", target],
  ["Aisha Kamara", "Head of Security", target],
  ["Owen Castellanos", "VP Sales", target],
  ["Hannah Brecht", "Head of Product", target],
  ["Rafael Mendes", "Principal Engineer", target],
  ["Mei Lin Zhou", "Staff Data Engineer", target],
  ["Jonah Pierce", "Director of Customer Success", target],
  ["Sofia Novak", "Controller", target],
  ["Kwame Asante", "Site Reliability Lead", target],
  ["Elena Varga", "Partner", buyer],
  ["Graham Holloway", "Principal", buyer],
  ["Nadia Farouk", "Operating Partner", buyer],
  ["Leo Achterberg", "Associate", buyer],
  ["Ines Carvalho", "Managing Director", vendors[5]],
  ["Ruth Adebayo", "Partner", vendors[4]],
  ["Colin MacRae", "Assessment Lead", vendors[3]],
  ["Yusuf Demir", "Relationship Manager", vendors[6]],
  ["Clara Oduya", "Director of Parking", customers[0]],
  ["Benedict Shaw", "VP Ground Transport", customers[1]],
  ["Maya Solberg", "Facilities Director", customers[2]],
  ["Arjun Mehta", "CIO", customers[3]],
  ["Lucia Ferrante", "Head of Operations", customers[4]],
  ["Theo Grant", "CEO", competitors[0]],
  ["Samira Haddad", "Engagement Manager", vendors[8]],
  ["Victor Osei", "Account Executive", vendors[1]],
  ["Greta Holm", "Solutions Architect", vendors[0]],
  ["Daniel Rook", "Former CTO", target],
  ["Imogen Blake", "Board Member", target],
  ["Felix Moreau", "Procurement Lead", customers[6]],
  ["Anika Sharma", "Data Protection Officer", target],
  ["Patrick Dunmore", "General Counsel", target],
];
const people = PEOPLE.map(([n, role, org]) => {
  const e = ent("person", n, { role });
  e.org = org;
  return e;
});
const P = (n) => byName.get(n);

// products (14)
const products = [
  ["Northwind Gate", "Access control for garages"],
  ["Northwind Pay", "Mobile parking payments"],
  ["CurbSense", "Curbside occupancy sensing"],
  ["FleetView", "Fleet permit management"],
  ["PermitHub", "Residential permits"],
  ["Enforcer Mobile", "Enforcement handhelds"],
  ["Northwind Insights", "Occupancy analytics"],
  ["ValetLink", "Valet ticketing"],
  ["EV Charge Connect", "EV charging integration"],
  ["Beacon API", "Partner API"],
  ["Parkline Go", "Competitor mobile app"],
  ["TollBridge", "Gateless tolling"],
  ["Citation Desk", "Citation processing"],
  ["Northwind Kiosk", "Pay station firmware"],
].map(([n, d]) => ent("product", n, { summary: d }));

// technologies (22)
const tech = [
  "Kubernetes", "PostgreSQL", "Apache Kafka", "React Native", "Go", "Python", "Terraform",
  "Redis", "Snowflake", "gRPC", "LPR firmware 4.2", "OpenTelemetry", "Elasticsearch", "Rust",
  "Java 8 billing monolith", "Airflow", "TensorFlow Lite", "Vault", "GraphQL gateway", "iOS SDK",
  "Android SDK", "MQTT broker",
].map((n) => ent("technology", n, {}));
const T = (n) => byName.get(n);

// locations (14)
const locations = [
  "Chicago", "Denver", "Austin", "Toronto", "Dublin", "Aldermoor", "Brightwater", "Oakhaven",
  "Kraków", "Lisbon", "us-east-1", "eu-west-1", "Phoenix", "Minneapolis",
].map((n) => ent("location", n, {}));
const L = (n) => byName.get(n);

// deals (6)
const deals = [
  ["Project Beacon", { stage: "Confirmatory diligence", value: "$410M" }],
  ["Series C 2023", { stage: "Closed", value: "$62M" }],
  ["Aldermoor renewal", { stage: "Negotiation", value: "$11.8M TCV" }],
  ["Brightwater expansion", { stage: "Signed", value: "$4.1M" }],
  ["Meridian credit facility", { stage: "Term sheet", value: "$120M" }],
  ["Parkline asset purchase", { stage: "Abandoned", value: "$18M" }],
].map(([n, p]) => ent("deal", n, p));
const D = (n) => byName.get(n);

// metrics (18)
const metrics = [
  ["ARR", "$48.2M"], ["Gross margin", "71%"], ["Net revenue retention", "118%"],
  ["Logo churn", "6.1%"], ["Adjusted EBITDA", "$9.7M"], ["Headcount", "312"],
  ["Platform uptime", "99.95%"], ["Customer count", "640"], ["CAC payback", "19 months"],
  ["R&D spend", "24% of revenue"], ["Transactions per month", "11.4M"], ["Top-10 customer share", "41%"],
  ["Aldermoor revenue share", "22%"], ["Mean time to restore", "38 minutes"],
  ["Deployment frequency", "14 per week"], ["Open critical vulnerabilities", "7"],
  ["Engineering attrition", "17%"], ["Hosting cost", "$3.9M"],
].map(([n, v]) => ent("metric", n, { value: v }));
const M = (n) => byName.get(n);

// risks (16)
const risks = [
  ["Key-person dependency on CTO", "high"],
  ["Single-region hosting", "high"],
  ["PCI scope creep", "medium"],
  ["LPR data retention", "high"],
  ["Customer concentration", "high"],
  ["Billing monolith technical debt", "medium"],
  ["SOC 2 control gaps", "medium"],
  ["AGPL license exposure", "low"],
  ["Firmware update pipeline", "medium"],
  ["Pricing pressure from Parkline", "medium"],
  ["Municipal procurement cycles", "low"],
  ["Engineering attrition risk", "medium"],
  ["Kafka cluster capacity", "low"],
  ["Unencrypted backups", "high"],
  ["Contract auto-renewal gaps", "low"],
  ["EV integration dependency", "low"],
].map(([n, s]) => ent("risk", n, { severity: s }));
const R = (n) => byName.get(n);

// ---- facts (edges) with the sentence that states each one -------------------------------------
const facts = [];
function fact(from, rel, to, sentence, props) {
  if (!from || !to) throw new Error(`bad fact ${rel}`);
  facts.push({ from, rel, to, sentence, props });
}

for (const p of people) {
  fact(p, "works_at", p.org, pick([
    `${p.name} serves as ${p.props.role} at ${p.org.name}.`,
    `${p.name}, ${p.props.role} of ${p.org.name}, joined the working session.`,
    `At ${p.org.name}, ${p.name} holds the ${p.props.role} role.`,
  ]));
}
const reports = [
  ["Dana Whitfield", "Marcus Oyelaran"], ["Priya Raman", "Marcus Oyelaran"], ["Owen Castellanos", "Marcus Oyelaran"],
  ["Tomas Lindqvist", "Priya Raman"], ["Aisha Kamara", "Priya Raman"], ["Rafael Mendes", "Tomas Lindqvist"],
  ["Mei Lin Zhou", "Tomas Lindqvist"], ["Kwame Asante", "Tomas Lindqvist"], ["Hannah Brecht", "Marcus Oyelaran"],
  ["Jonah Pierce", "Owen Castellanos"], ["Sofia Novak", "Dana Whitfield"], ["Anika Sharma", "Patrick Dunmore"],
  ["Patrick Dunmore", "Marcus Oyelaran"], ["Graham Holloway", "Elena Varga"], ["Leo Achterberg", "Graham Holloway"],
];
for (const [a, b] of reports) fact(P(a), "reports_to", P(b), `${a} reports directly to ${b}.`);

for (const c of customers) {
  fact(c, "customer_of", target, `${c.name} is a ${c.props.segment.toLowerCase()} customer of ${target.name}.`);
}
for (const c of competitors) fact(c, "competes_with", target, `${c.name} competes with ${target.name} in several metro markets.`);
for (const v of vendors.slice(0, 3)) fact(target, "uses_vendor", v, `${target.name} relies on ${v.name} for ${v.props.role.toLowerCase()}.`);
fact(vendors[3], "assessed", target, `${vendors[3].name} performed the external security assessment of ${target.name}.`);
fact(vendors[4], "advises", buyer, `${vendors[4].name} is acting as legal counsel to ${buyer.name}.`);
fact(vendors[5], "advises", target, `${vendors[5].name} runs the sale process on behalf of ${target.name}.`);
fact(vendors[6], "lends_to", target, `${vendors[6].name} provides the revolving credit line to ${target.name}.`);
fact(vendors[7], "supplies", target, `${target.name} moved its analytics to ${vendors[7].name} last year.`);
fact(vendors[8], "advises", buyer, `${vendors[8].name} delivered the commercial diligence report to ${buyer.name}.`);
fact(vendors[9], "insures", target, `${vendors[9].name} underwrites the cyber policy for ${target.name}.`);

const productTech = {
  "Northwind Gate": ["Go", "PostgreSQL", "LPR firmware 4.2", "MQTT broker", "Kubernetes"],
  "Northwind Pay": ["React Native", "iOS SDK", "Android SDK", "Java 8 billing monolith", "Redis"],
  CurbSense: ["TensorFlow Lite", "Rust", "MQTT broker", "Apache Kafka"],
  FleetView: ["Python", "PostgreSQL", "GraphQL gateway"],
  PermitHub: ["Python", "PostgreSQL", "Elasticsearch"],
  "Enforcer Mobile": ["Android SDK", "LPR firmware 4.2"],
  "Northwind Insights": ["Snowflake", "Airflow", "Python", "Apache Kafka"],
  ValetLink: ["React Native", "gRPC"],
  "EV Charge Connect": ["Go", "gRPC"],
  "Beacon API": ["GraphQL gateway", "Go", "Vault"],
  TollBridge: ["Rust", "LPR firmware 4.2", "Apache Kafka"],
  "Citation Desk": ["Java 8 billing monolith", "PostgreSQL"],
  "Northwind Kiosk": ["Rust", "MQTT broker"],
};
for (const [pn, ts] of Object.entries(productTech)) {
  for (const tn of ts) {
    fact(byName.get(pn), "built_on", T(tn), pick([
      `${pn} is built on ${tn}.`,
      `The ${pn} stack depends on ${tn}.`,
      `Engineering confirmed that ${pn} runs on ${tn}.`,
    ]));
  }
}
for (const pr of products) {
  if (pr.name === "Parkline Go") fact(competitors[0], "offers", pr, `${competitors[0].name} markets ${pr.name} as a direct alternative.`);
  else fact(target, "offers", pr, `${target.name} sells ${pr.name} (${pr.props.summary.toLowerCase()}).`);
}
const techDeps = [
  ["Kubernetes", "Terraform"], ["Apache Kafka", "Kubernetes"], ["PostgreSQL", "Vault"], ["Elasticsearch", "Kubernetes"],
  ["Airflow", "Snowflake"], ["GraphQL gateway", "gRPC"], ["OpenTelemetry", "Kubernetes"], ["Redis", "Kubernetes"],
];
for (const [a, b] of techDeps) fact(T(a), "depends_on", T(b), `${a} in production is provisioned through ${b}.`);

const locFacts = [
  [target, "Chicago"], [target, "Denver"], [target, "Kraków"], [buyer, "Toronto"], [vendors[0], "us-east-1"],
  [customers[0], "Aldermoor"], [customers[1], "Brightwater"], [customers[2], "Oakhaven"], [vendors[3], "Dublin"],
  [vendors[5], "Austin"], [customers[6], "Minneapolis"], [competitors[0], "Phoenix"], [vendors[4], "Lisbon"],
];
for (const [o, l] of locFacts) fact(o, "located_in", L(l), `${o.name} has a significant presence in ${l}.`);
fact(T("Kubernetes"), "hosted_in", L("us-east-1"), `All production Kubernetes clusters run in us-east-1.`);
fact(T("Snowflake"), "hosted_in", L("eu-west-1"), `The Snowflake account for EU customers lives in eu-west-1.`);

const dealFacts = [
  ["Project Beacon", buyer, "acquirer"], ["Project Beacon", target, "target"], ["Project Beacon", vendors[5], "advisor"],
  ["Project Beacon", vendors[4], "counsel"], ["Project Beacon", vendors[8], "diligence"], ["Series C 2023", target, "issuer"],
  ["Aldermoor renewal", customers[0], "counterparty"], ["Aldermoor renewal", target, "vendor"],
  ["Brightwater expansion", customers[1], "counterparty"], ["Meridian credit facility", vendors[6], "lender"],
  ["Meridian credit facility", target, "borrower"], ["Parkline asset purchase", competitors[0], "seller"],
  ["Parkline asset purchase", target, "buyer"],
];
for (const [d, o, role] of dealFacts) fact(D(d), "involves", o, `${d} involves ${o.name} as ${role}.`);
const dealLeads = [
  ["Elena Varga", "Project Beacon"], ["Graham Holloway", "Project Beacon"], ["Ines Carvalho", "Project Beacon"],
  ["Dana Whitfield", "Meridian credit facility"], ["Owen Castellanos", "Aldermoor renewal"], ["Jonah Pierce", "Brightwater expansion"],
  ["Marcus Oyelaran", "Series C 2023"], ["Ruth Adebayo", "Project Beacon"], ["Samira Haddad", "Project Beacon"],
];
for (const [p, d] of dealLeads) fact(P(p), "leads", D(d), `${p} is leading ${d}.`);

const metricFacts = [
  ["ARR", target], ["Gross margin", target], ["Net revenue retention", target], ["Logo churn", target],
  ["Adjusted EBITDA", target], ["Headcount", target], ["Platform uptime", byName.get("Northwind Gate")],
  ["Customer count", target], ["CAC payback", target], ["R&D spend", target],
  ["Transactions per month", byName.get("Northwind Pay")], ["Top-10 customer share", target],
  ["Aldermoor revenue share", customers[0]], ["Mean time to restore", target], ["Deployment frequency", target],
  ["Open critical vulnerabilities", target], ["Engineering attrition", target], ["Hosting cost", vendors[0]],
];
for (const [m, o] of metricFacts) {
  fact(M(m), "measures", o, pick([
    `${m} for ${o.name} stands at ${M(m).props.value}.`,
    `Management reported ${m.toLowerCase()} of ${M(m).props.value} for ${o.name}.`,
    `${o.name}'s ${m.toLowerCase()} was ${M(m).props.value} at the last close.`,
  ]));
}
const riskFacts = [
  ["Key-person dependency on CTO", P("Priya Raman")], ["Key-person dependency on CTO", target],
  ["Single-region hosting", L("us-east-1")], ["Single-region hosting", byName.get("Northwind Gate")],
  ["PCI scope creep", byName.get("Northwind Pay")], ["PCI scope creep", vendors[1]],
  ["LPR data retention", byName.get("Enforcer Mobile")], ["LPR data retention", T("LPR firmware 4.2")],
  ["Customer concentration", customers[0]], ["Customer concentration", target],
  ["Billing monolith technical debt", T("Java 8 billing monolith")], ["Billing monolith technical debt", byName.get("Citation Desk")],
  ["SOC 2 control gaps", target], ["AGPL license exposure", byName.get("Northwind Insights")],
  ["Firmware update pipeline", byName.get("Northwind Kiosk")], ["Pricing pressure from Parkline", competitors[0]],
  ["Municipal procurement cycles", customers[8]], ["Engineering attrition risk", M("Engineering attrition")],
  ["Kafka cluster capacity", T("Apache Kafka")], ["Unencrypted backups", T("PostgreSQL")],
  ["Contract auto-renewal gaps", customers[4]], ["EV integration dependency", byName.get("EV Charge Connect")],
  ["Single-region hosting", vendors[0]], ["LPR data retention", customers[0]],
];
for (const [r, o] of riskFacts) {
  fact(R(r), "affects", o, pick([
    `${r} directly affects ${o.name}.`,
    `The team flagged ${r.toLowerCase()} as a concern for ${o.name}.`,
    `${o.name} is exposed to ${r.toLowerCase()}.`,
  ]));
}
const owners = [
  ["Aisha Kamara", "SOC 2 control gaps"], ["Aisha Kamara", "Unencrypted backups"], ["Kwame Asante", "Single-region hosting"],
  ["Anika Sharma", "LPR data retention"], ["Tomas Lindqvist", "Billing monolith technical debt"],
  ["Dana Whitfield", "Customer concentration"], ["Rafael Mendes", "Kafka cluster capacity"], ["Patrick Dunmore", "AGPL license exposure"],
  ["Hannah Brecht", "EV integration dependency"], ["Colin MacRae", "SOC 2 control gaps"],
];
for (const [p, r] of owners) fact(P(p), "owns", R(r), `${p} owns remediation of ${r.toLowerCase()}.`);
const expertise = [
  ["Rafael Mendes", "Apache Kafka"], ["Mei Lin Zhou", "Snowflake"], ["Mei Lin Zhou", "Airflow"], ["Kwame Asante", "Kubernetes"],
  ["Kwame Asante", "Terraform"], ["Priya Raman", "Rust"], ["Tomas Lindqvist", "Go"], ["Greta Holm", "Kubernetes"],
  ["Daniel Rook", "Java 8 billing monolith"], ["Aisha Kamara", "Vault"], ["Hannah Brecht", "GraphQL gateway"],
];
for (const [p, t] of expertise) fact(P(p), "expert_in", T(t), `${p} is the internal expert on ${t}.`);
const productCustomers = [
  ["Northwind Gate", customers[1]], ["Northwind Gate", customers[5]], ["Northwind Pay", customers[0]], ["CurbSense", customers[0]],
  ["PermitHub", customers[8]], ["FleetView", customers[6]], ["Enforcer Mobile", customers[0]], ["Northwind Insights", customers[2]],
  ["ValetLink", customers[3]], ["TollBridge", customers[1]], ["Citation Desk", customers[8]], ["Northwind Kiosk", customers[7]],
  ["Northwind Gate", customers[9]], ["Northwind Pay", customers[4]],
];
for (const [pn, c] of productCustomers) fact(byName.get(pn), "deployed_at", c, `${pn} is deployed at ${c.name}.`);
const contacts = [
  ["Clara Oduya", "Aldermoor renewal"], ["Benedict Shaw", "Brightwater expansion"], ["Felix Moreau", "Aldermoor renewal"],
];
for (const [p, d] of contacts) fact(P(p), "negotiates", D(d), `${p} is negotiating ${d} for the customer.`);
fact(P("Theo Grant"), "leads", D("Parkline asset purchase"), `Theo Grant led the Parkline side of the Parkline asset purchase.`);
fact(P("Imogen Blake"), "sits_on_board", target, `Imogen Blake sits on the board of Northwind Mobility.`);
fact(P("Daniel Rook"), "built", T("Java 8 billing monolith"), `Daniel Rook originally built the Java 8 billing monolith in 2015.`);
fact(P("Nadia Farouk"), "advises", D("Project Beacon"), `Nadia Farouk will own the 100-day plan after Project Beacon closes.`);
fact(P("Colin MacRae"), "assessed", byName.get("Northwind Gate"), `Colin MacRae ran the penetration test on Northwind Gate.`);
fact(P("Yusuf Demir"), "manages", D("Meridian credit facility"), `Yusuf Demir manages the Meridian credit facility relationship.`);
fact(P("Victor Osei"), "supports", byName.get("Northwind Pay"), `Victor Osei is the Kestrel Payments contact for Northwind Pay.`);
fact(P("Leo Achterberg"), "tracks", M("ARR"), `Leo Achterberg maintains the ARR bridge in the model.`);
fact(P("Sofia Novak"), "tracks", M("Adjusted EBITDA"), `Sofia Novak prepares the monthly adjusted EBITDA reconciliation.`);
fact(P("Arjun Mehta"), "evaluates", byName.get("ValetLink"), `Arjun Mehta is evaluating a wider ValetLink rollout.`);
fact(P("Maya Solberg"), "uses", byName.get("Northwind Insights"), `Maya Solberg relies on Northwind Insights for campus occupancy.`);
fact(P("Lucia Ferrante"), "uses", byName.get("Northwind Pay"), `Lucia Ferrante's team runs Northwind Pay across 40 retail sites.`);
fact(competitors[1], "competes_with", competitors[0], `CurbCo and Parkline Systems overlap heavily in curb management.`);
fact(competitors[2], "partners_with", competitors[0], `Metermind resells Parkline Go in two states.`);

// ---- documents -------------------------------------------------------------------------------
const DOCS = [
  { name: "Northwind CIM 2026.pdf", pages: 48, themes: ["organization", "product", "metric", "deal"], intro: "Confidential Information Memorandum — Northwind Mobility. Prepared by Corbel Advisory for prospective acquirers." },
  { name: "Management presentation.pptx", pages: 36, themes: ["person", "product", "metric"], intro: "Management presentation to Halvard Capital. Strategy, product roadmap and financial profile." },
  { name: "Tech DD findings.docx", pages: 22, themes: ["technology", "risk", "product"], intro: "Technology due diligence — findings and recommendations for Project Beacon." },
  { name: "Security assessment — Tessellate.pdf", pages: 31, themes: ["risk", "technology"], intro: "External security assessment by Tessellate Security. Scope: Northwind Gate, Northwind Pay, cloud estate." },
  { name: "Customer call — Brightwater.md", pages: 4, themes: ["organization", "person", "product"], intro: "Customer reference call with Brightwater Airports. Interviewer: Graham Holloway." },
  { name: "Customer call — Aldermoor.md", pages: 5, themes: ["organization", "person", "deal"], intro: "Customer reference call with the City of Aldermoor parking department." },
  { name: "Q2 board deck.pdf", pages: 28, themes: ["metric", "deal", "risk"], intro: "Northwind Mobility board of directors — Q2 update." },
  { name: "Commercial DD — Ostrander.pdf", pages: 54, themes: ["organization", "metric", "risk"], intro: "Commercial due diligence report prepared by Ostrander Group for Halvard Capital." },
  { name: "Org chart.xlsx", pages: 3, themes: ["person"], intro: "Northwind Mobility organisation chart, as provided in the data room." },
  { name: "Architecture overview.md", pages: 9, themes: ["technology", "product", "location"], intro: "Platform architecture overview written by the Northwind engineering team." },
  { name: "SOW — Phase 1 diligence.pdf", pages: 7, themes: ["deal", "organization", "person"], intro: "Statement of work for Phase 1 diligence on Project Beacon." },
  { name: "Interview notes — P. Raman.docx", pages: 6, themes: ["person", "technology", "risk"], intro: "Notes from the CTO interview. Attendees: Priya Raman, Graham Holloway, Colin MacRae." },
];

const typeOfFact = (f) => [f.from.type, f.to.type];
const HEADINGS = {
  organization: ["Company overview", "Customers", "Competitive landscape", "Partners"],
  person: ["Leadership", "Organisation", "People"],
  product: ["Products", "Product portfolio", "Roadmap"],
  technology: ["Architecture", "Platform", "Infrastructure"],
  risk: ["Key risks", "Findings", "Remediation"],
  metric: ["Financial profile", "KPIs", "Unit economics"],
  deal: ["Transaction", "Process", "Pipeline"],
  location: ["Footprint", "Hosting"],
};
const FILLER = [
  "The data room was updated on the morning of the session.",
  "Figures are unaudited and presented on a trailing-twelve-month basis.",
  "Management expects to close the gap within two quarters.",
  "No further detail was provided in the materials reviewed.",
  "This point should be confirmed during confirmatory diligence.",
  "Follow-up questions were logged in the tracker.",
  "The team walked through the supporting schedules in detail.",
];

const documents = [];
const usedFactsPerDoc = new Map();
let docIdx = 0;
for (const spec of DOCS) {
  docIdx++;
  // Real-engine shapes (verified against the frozen sidecar): an ingested file's doc_id AND source
  // are its basename; versions, chunks and assets carry prefixed content-addressed ids.
  const doc_id = spec.name;
  const dvid = `docver:${doc_id}:v1`;
  const paged = /\.(pdf|pptx|docx|xlsx)$/i.test(spec.name);
  const relevant = shuffle(facts.filter((f) => typeOfFact(f).some((t) => spec.themes.includes(t))));
  const take = relevant.slice(0, Math.min(relevant.length, 26 + Math.floor(rnd() * 16)));
  // group by the theme of the from-entity for headings
  const groups = new Map();
  for (const f of take) {
    const th = spec.themes.find((t) => t === f.from.type || t === f.to.type) || spec.themes[0];
    if (!groups.has(th)) groups.set(th, []);
    groups.get(th).push(f);
  }
  let text = spec.intro + "\n\n";
  const sentences = [];
  const sections = [];
  const perPage = Math.max(1, Math.ceil(take.length / spec.pages));
  let n = 0;
  for (const [th, fs] of groups) {
    const heading = pick(HEADINGS[th]);
    const hStart = text.length;
    text += heading + "\n\n";
    sections.push({ heading, start: hStart });
    let para = [];
    for (const f of fs) {
      para.push(f);
      if (para.length >= 3 + Math.floor(rnd() * 2)) {
        for (const pf of para) {
          const s = pf.sentence;
          const start = text.length;
          text += s + " ";
          sentences.push({ fact: pf, start, end: start + s.length, heading, page: 1 + Math.floor(n / perPage) });
          n++;
        }
        if (rnd() < 0.45) text += pick(FILLER) + " ";
        text = text.trimEnd() + "\n\n";
        para = [];
      }
    }
    if (para.length) {
      for (const pf of para) {
        const s = pf.sentence;
        const start = text.length;
        text += s + " ";
        sentences.push({ fact: pf, start, end: start + s.length, heading, page: 1 + Math.floor(n / perPage) });
        n++;
      }
      text = text.trimEnd() + "\n\n";
    }
  }
  text = text.trimEnd() + "\n";
  // chunks: consecutive sentences, ~3 per chunk, never crossing a heading
  const chunks = [];
  let cur = [];
  const flush = () => {
    if (!cur.length) return;
    const start = cur[0].start;
    const end = cur[cur.length - 1].end;
    chunks.push({
      chunk_id: `chunk:${dvid}:${String(chunks.length).padStart(6, "0")}:${hex(12)}`,
      start,
      end,
      text: text.slice(start, end),
      page: paged ? cur[0].page : null,
      heading_path: `${spec.name.replace(/\.[a-z]+$/i, "")} > ${cur[0].heading}`,
      entities: Array.from(new Set(cur.flatMap((s) => [s.fact.from.id, s.fact.to.id]))),
    });
    cur = [];
  };
  for (const s of sentences) {
    if (cur.length && (cur.length >= 3 || cur[0].heading !== s.heading)) flush();
    cur.push(s);
  }
  flush();
  const mentioned = Array.from(new Set(sentences.flatMap((s) => [s.fact.from.id, s.fact.to.id])));
  const day = 3 + docIdx * 2;
  documents.push({
    doc_id,
    source: spec.name,
    document_version_id: dvid,
    asset_id: `asset:sha256:${hex(64)}`,
    name: spec.name,
    pages: spec.pages,
    text,
    chunks,
    links: mentioned,
    observed_at: new Date(Date.UTC(2026, 8, day, 9 + (docIdx % 7), 12 * (docIdx % 5))).toISOString(),
    byte_size: Math.round(text.length * (spec.name.endsWith(".pdf") ? 38 : spec.name.endsWith(".md") ? 1.02 : 14)),
    extraction_requested_at: docIdx % 4 === 1 ? new Date(Date.UTC(2026, 8, day, 11, 40)).toISOString() : null,
    extraction_requested_agent: docIdx % 4 === 1 ? "claude-code" : null,
    sentences: sentences.map((s) => ({ from: s.fact.from.id, to: s.fact.to.id, rel: s.fact.rel, start: s.start, end: s.end })),
  });
  usedFactsPerDoc.set(doc_id, sentences);
}

// ---- proposals -----------------------------------------------------------------------------------
// Pending findings cite REAL spans in the documents above. New entities are sentences appended to
// the documents they come from, so the evidence quote is genuine text in the document body.
const proposals = [];
let pidN = 0;
const pid = () => `p_${(++pidN).toString().padStart(3, "0")}_${hex(8)}`;
function appendSentence(doc, sentence) {
  const start = doc.text.length;
  doc.text += sentence + "\n";
  return { doc_id: doc.doc_id, chunk_id: doc.chunks[doc.chunks.length - 1].chunk_id, char_start: start, char_end: start + sentence.length };
}
function evidenceForFact(f) {
  for (const d of documents) {
    const s = d.sentences.find((x) => x.from === f.from.id && x.to === f.to.id && x.rel === f.rel);
    if (s) return { doc_id: d.doc_id, chunk_id: d.chunks[0].chunk_id, char_start: s.start, char_end: s.end };
  }
  return null;
}
const docBy = (i) => documents[i];

// new entity findings (with their own new sentences)
const NEW_ENTITIES = [
  [2, "technology", "Istio service mesh", { status: "pilot" }, "A pilot of Istio service mesh is running in the staging cluster.", { signals: 2, repetition: 2, connected: true }],
  [2, "risk", "No disaster recovery test since 2024", { severity: "high" }, "There has been no disaster recovery test since 2024, which the team acknowledged.", { signals: 3, repetition: 1, connected: true, valued: true }],
  [3, "risk", "Shared admin credentials on kiosks", { severity: "high" }, "Testers found shared admin credentials on kiosks deployed at three sites.", { signals: 2, connected: true, valued: true }],
  [4, "person", "Harriet Lowe", { role: "Airport Operations Manager" }, "Harriet Lowe, Airport Operations Manager, described Northwind Gate as 'the least painful system we run'.", { signals: 3, repetition: 2, connected: true, proper: true }],
  [5, "person", "Desmond Achebe", { role: "Parking Enforcement Supervisor" }, "Desmond Achebe supervises parking enforcement and uses Enforcer Mobile daily.", { signals: 2, proper: true, connected: true }],
  [6, "metric", "Pipeline coverage", { value: "3.1x" }, "Pipeline coverage for the second half stands at 3.1x.", { signals: 2, valued: true }],
  [7, "organization", "Vantage Curb", { industry: "Curb management" }, "Vantage Curb is an emerging challenger backed by a municipal fund.", { signals: 2, proper: true }],
  [7, "metric", "Win rate vs Parkline", { value: "58%" }, "Northwind's win rate vs Parkline over the last eight quarters is 58%.", { signals: 2, valued: true, connected: true }],
  [9, "technology", "Debezium", {}, "Change data capture from PostgreSQL uses Debezium into Kafka.", { signals: 2, connected: true, proper: true }],
  [9, "location", "ap-southeast-2", {}, "A proof-of-concept tenant has been stood up in ap-southeast-2.", { signals: 1, proper: true }],
  [11, "risk", "Undocumented on-call rotation", { severity: "medium" }, "Priya noted an undocumented on-call rotation that relies on two engineers.", { signals: 2, connected: true }],
  [11, "person", "Ben Okafor", { role: "Security Engineer" }, "Ben Okafor, a security engineer, left in July and has not been replaced.", { signals: 2, proper: true }],
  [0, "product", "Northwind Reserve", { summary: "Advance booking" }, "Northwind Reserve, an advance-booking product, launches in Q4.", { signals: 2, proper: true, connected: true }],
  [0, "location", "Seattle", {}, "A sales office opened in Seattle in March.", { signals: 1, proper: true }],
  [10, "deal", "Phase 2 diligence", { stage: "Scoping" }, "Phase 2 diligence will be scoped after the management meeting.", { signals: 1, connected: true }],
  [1, "metric", "Payments take rate", { value: "2.4%" }, "The payments take rate is 2.4% of processed volume.", { signals: 2, valued: true }],
  [8, "person", "Wendell Price", { role: "VP Finance" }, "Wendell Price joins as VP Finance reporting to the CFO in October.", { signals: 2, proper: true, connected: true }],
  [3, "risk", "Expired TLS certificates", { severity: "medium" }, "Two customer-facing endpoints were serving expired TLS certificates during testing.", { signals: 2, valued: true }],
  // weak / isolated rows — the kind a reviewer should see ranked last
  [2, "technology", "templates", {}, "Configuration templates are stored alongside the code.", { signals: 0, isolated: true }],
  [7, "metric", "training", {}, "Some training was delivered to regional teams.", { signals: 0, isolated: true }],
  [0, "product", "point of sale", {}, "Integration with point of sale systems is available on request.", { signals: 0, isolated: true }],
  [6, "metric", "staffing", {}, "Staffing remained flat during the quarter.", { signals: 0, isolated: true }],
  [3, "technology", "logging", {}, "Logging is enabled on most services.", { signals: 0, isolated: true }],
];
for (const [di, type, name, props, sentence, sal] of NEW_ENTITIES) {
  const ev = appendSentence(docBy(di), sentence);
  proposals.push({
    proposal_id: pid(),
    origin: "document_extraction",
    status: "pending",
    change: { kind: "entity", entity_type: type, entity_key: name, properties: { name, ...props } },
    evidence: [ev],
    rationale: "Found by the bundled extraction model; basis extracted",
    actor: "assistant",
    auto_accepted: false,
    reconcile: { verb: "add" },
    salience: { repetition: 1, connected: false, valued: false, proper: false, looks_like_a_quantity: false, isolated: false, ...sal },
  });
}

// the contradiction: a later call says Dana is COO
{
  const ev = appendSentence(docBy(4), "Dana Whitfield, who moved into the Chief Operating Officer role in August, will own the integration.");
  proposals.unshift({
    proposal_id: pid(),
    origin: "document_extraction",
    status: "pending",
    change: { kind: "entity", entity_type: "person", entity_key: "Dana Whitfield", properties: { name: "Dana Whitfield", role: "Chief Operating Officer" } },
    evidence: [ev],
    rationale: "The Brightwater call names Dana Whitfield as COO; the org chart says CFO.",
    actor: "spotter",
    auto_accepted: false,
    reconcile: {
      verb: "conflict",
      reason: "role is single-valued and already set",
      conflicts: { role: { known: "Chief Financial Officer", incoming: "Chief Operating Officer" } },
    },
    salience: { repetition: 2, connected: true, valued: true, proper: true, signals: 4, isolated: false },
  });
}
// enrichments
for (const [di, name, type, props, sentence] of [
  [6, "ARR", "metric", { name: "ARR", as_of: "2026-06-30", growth: "31% YoY" }, "ARR grew 31% year over year as of June 30."],
  [3, "Unencrypted backups", "risk", { name: "Unencrypted backups", remediation_eta: "Q1 2027" }, "Encryption of database backups is scheduled for Q1 2027."],
]) {
  const ev = appendSentence(docBy(di), sentence);
  proposals.push({
    proposal_id: pid(), origin: "document_extraction", status: "pending",
    change: { kind: "entity", entity_type: type, entity_key: name, properties: props },
    evidence: [ev], actor: "spotter", auto_accepted: false,
    reconcile: { verb: "update", reason: "adds properties to an existing entity" },
    salience: { repetition: 2, connected: true, valued: true, proper: true, signals: 4, isolated: false },
  });
}
// a restatement
{
  const f = facts.find((x) => x.rel === "works_at" && x.from.name === "Priya Raman");
  const ev = evidenceForFact(f);
  proposals.push({
    proposal_id: pid(), origin: "document_extraction", status: "pending",
    change: { kind: "entity", entity_type: "person", entity_key: "Priya Raman", properties: { name: "Priya Raman", role: "Chief Technology Officer" } },
    evidence: ev ? [ev] : [], actor: "spotter", auto_accepted: false,
    reconcile: { verb: "noop", reason: "already known with the same values" },
    salience: { repetition: 3, connected: true, valued: true, proper: true, signals: 4, isolated: false },
  });
}
// relationship findings — edges the graph does not have yet, with new sentences
for (const [di, fromT, fromK, rel, toT, toK, sentence] of [
  [2, "technology", "Istio service mesh", "depends_on", "technology", "Kubernetes", "Istio service mesh would sit on the existing Kubernetes clusters."],
  [4, "person", "Harriet Lowe", "works_at", "organization", "Brightwater Airports", "Harriet Lowe has run ground operations at Brightwater Airports for six years."],
  [3, "risk", "Shared admin credentials on kiosks", "affects", "product", "Northwind Kiosk", "The shared credentials issue affects every Northwind Kiosk on firmware below 3.0."],
  [5, "person", "Desmond Achebe", "works_at", "organization", "City of Aldermoor", "Desmond Achebe has been with the City of Aldermoor since 2019."],
  [11, "person", "Priya Raman", "owns", "risk", "Undocumented on-call rotation", "Priya Raman agreed to own documenting the on-call rotation."],
  [9, "technology", "Debezium", "depends_on", "technology", "Apache Kafka", "Debezium publishes change events onto Apache Kafka topics."],
  [7, "organization", "Vantage Curb", "competes_with", "organization", "Northwind Mobility", "Vantage Curb now competes with Northwind Mobility in two RFPs."],
  [0, "product", "Northwind Reserve", "built_on", "technology", "Go", "Northwind Reserve is being built on the same Go services as Northwind Gate."],
  [6, "person", "Owen Castellanos", "leads", "deal", "Brightwater expansion", "Owen Castellanos personally led the Brightwater expansion negotiation."],
  [1, "metric", "Payments take rate", "measures", "product", "Northwind Pay", "The take rate applies to all Northwind Pay transactions."],
]) {
  const ev = appendSentence(docBy(di), sentence);
  proposals.push({
    proposal_id: pid(), origin: "document_extraction", status: "pending",
    change: { kind: "relationship", rel_key: rel, from_type: fromT, from_key: fromK, to_type: toT, to_key: toK },
    evidence: [ev], actor: "spotter", auto_accepted: false, reconcile: { verb: "add" },
  });
}
// decisions: merge, alias, extend
proposals.push({
  proposal_id: pid(), origin: "duplicate", status: "pending",
  change: { kind: "merge", entity_type: "organization", winner_key: "Northwind Mobility", loser_key: "Northwind Mobility Inc." },
  evidence: [], rationale: "Same name after removing the legal suffix; 14 shared neighbours.", actor: "propose_duplicates", auto_accepted: false,
});
{
  const ev = appendSentence(docBy(7), "Several customers simply refer to the company as NWM.");
  proposals.push({
    proposal_id: pid(), origin: "document_extraction", status: "pending",
    change: { kind: "alias", entity_type: "organization", canonical_key: "Northwind Mobility", alias_key: "NWM" },
    evidence: [ev], rationale: "Abbreviation used by customers in the commercial report.", actor: "spotter", auto_accepted: false,
  });
}
proposals.push({
  proposal_id: pid(), origin: "drift", status: "pending",
  change: { kind: "extend", entity_type: "risk", property: "remediation_eta" },
  evidence: [], rationale: "11 risk findings carried a remediation date the schema has nowhere to store.", actor: "propose_drift", auto_accepted: false,
});

// resolved history: accepted (some automatic) and rejected
const acceptedFacts = shuffle(facts).slice(0, 18);
acceptedFacts.forEach((f, i) => {
  const ev = evidenceForFact(f);
  const auto = i % 3 !== 0;
  proposals.push({
    proposal_id: pid(), origin: "document_extraction",
    status: i < 13 ? "accepted" : "rejected",
    change: { kind: "relationship", rel_key: f.rel, from_type: f.from.type, from_key: f.from.name, to_type: f.to.type, to_key: f.to.name },
    evidence: ev ? [ev] : [], actor: "spotter",
    resolved_by: i < 13 && auto ? "auto_accept" : "joe",
    resolved_at: new Date(Date.UTC(2026, 8, 20, 10, i * 3)).toISOString(),
    resolution_reason: i >= 13 ? pick(["Duplicate of an existing edge", "Misread — this is a prospect, not a customer", "Too vague to be useful"]) : null,
    auto_accepted: i < 13 && auto,
    confidence: i < 13 && auto ? Math.round((0.9 + rnd() * 0.09) * 100) / 100 : null,
    auto_accept_threshold: i < 13 && auto ? 0.9 : null,
  });
});

// ---- graph snapshot (viewdata) ---------------------------------------------------------------
// Two entities exist only as duplicates/aliases in proposals; the graph holds the canonical ones.
const loser = ent("organization", "Northwind Mobility Inc.", { industry: "Parking technology" });
fact(loser, "located_in", L("Chicago"), "Northwind Mobility Inc. is registered in Chicago.");

const entities = E.map((e) => ({ id: e.id, type: e.type, name: e.name, props: e.props }));
const relationships = facts.map((f) => ({ from: f.from.id, to: f.to.id, rel: f.rel }));

// ---- topology ------------------------------------------------------------------------------------
const topology = {
  vertical: "tech-diligence",
  entities: [
    { key: "organization", label: "Organization", properties: ["name", "industry", "segment", "role", "founded", "hq", "aum"], resolution_keys: ["name"], description: "A company, public body or firm: the target, the buyer, customers, vendors and competitors.", display_property: "name", expected: ["industry"] },
    { key: "person", label: "Person", properties: ["name", "role", "email"], resolution_keys: ["name"], description: "An individual named in the material — management, advisors, customer contacts.", single_valued: ["role"], expected: ["role"], expected_relationships: ["works_at"] },
    { key: "product", label: "Product", properties: ["name", "summary", "launch"], resolution_keys: ["name"], description: "Something the target or a competitor sells." },
    { key: "technology", label: "Technology", properties: ["name", "status", "version"], resolution_keys: ["name"], description: "A language, framework, datastore or platform component in the stack.", enums: { status: ["production", "pilot", "deprecated"] } },
    { key: "location", label: "Location", properties: ["name"], resolution_keys: ["name"], description: "A city, office or cloud region." },
    { key: "deal", label: "Deal", properties: ["name", "stage", "value"], resolution_keys: ["name"], description: "A transaction, contract or financing event.", enums: { stage: ["Scoping", "Term sheet", "Negotiation", "Signed", "Closed", "Abandoned", "Confirmatory diligence"] } },
    { key: "metric", label: "Metric", properties: ["name", "value", "as_of", "growth"], resolution_keys: ["name"], description: "A reported number: financial, operational or engineering KPI.", property_types: { value: "string" } },
    { key: "risk", label: "Risk", properties: ["name", "severity", "remediation_eta"], resolution_keys: ["name"], description: "A diligence finding that could affect value or the 100-day plan.", enums: { severity: ["low", "medium", "high"] } },
  ],
  relationships: [],
  metrics: [{ name: "ARR", unit: "USD" }, { name: "Gross margin", unit: "%" }],
  queries: [
    { id: "risks_by_severity", description: "Every risk, grouped by severity", params: {} },
    { id: "customer_concentration", description: "Customers ranked by revenue share", params: {} },
  ],
};
const relTypes = new Map();
for (const f of facts) {
  const k = `${f.rel}|${f.from.type}|${f.to.type}`;
  relTypes.set(k, (relTypes.get(k) ?? 0) + 1);
}
const relSeen = new Set();
for (const k of relTypes.keys()) {
  const [rel, from, to] = k.split("|");
  if (relSeen.has(rel)) continue;
  relSeen.add(rel);
  topology.relationships.push({ key: rel, rel_type: rel.toUpperCase(), from, to });
}

// ---- shell -----------------------------------------------------------------------------------------
const shell = {
  profiles: {
    active: "project-beacon",
    profiles: [
      { name: "project-beacon", topology: "tech-diligence", active: true },
      { name: "personal", topology: "personal", active: false },
      { name: "aldermoor-rfp", topology: "tech-diligence", active: false },
    ],
  },
  memory_status_extra: {
    version: "0.3.0.dev0",
    ready: true,
    readiness: { topology: true, log: true, schema: true, graph: true, projection_up_to_date: true, backend: "kuzu" },
    capture: { pending_inbox: 0, config: { enabled: true } },
    token_savings_session: { saved_tokens: 184220, recalls: 37 },
  },
  other_memories: [
    { name: "personal", entities: 412, relationships: 988, documents: 57 },
    { name: "aldermoor-rfp", entities: 38, relationships: 51, documents: 4 },
  ],
  templates: [
    { name: "tech-diligence", types: ["organization", "person", "product", "technology", "location", "deal", "metric", "risk"], described: true, summary: "Companies, people, products and risks in a technology due-diligence." },
    { name: "research", types: ["paper", "author", "concept", "dataset", "method"], described: true, summary: "Papers, authors and the ideas that connect them." },
    { name: "crm", types: ["person", "organization", "opportunity", "meeting"], described: false },
    { name: "personal", types: ["project", "capability", "implementation", "person"], described: false },
  ],
  clients: [
    { client: "Claude Code", wired: true, path: "/Users/demo/.claude.json" },
    { client: "Claude Desktop", wired: true, path: "/Users/demo/Library/Application Support/Claude/claude_desktop_config.json" },
    { client: "Codex", wired: false, path: "/Users/demo/.codex/config.toml" },
    { client: "Cursor", wired: false, path: null },
  ],
  agents: [
    { id: "claude-code", name: "Claude Code", wired: true, launchable: true, cli_path: "/Users/demo/.local/bin/claude", config_path: "/Users/demo/.claude.json" },
    { id: "codex", name: "Codex", wired: false, launchable: true, cli_path: "/opt/homebrew/bin/codex", config_path: "/Users/demo/.codex/config.toml" },
    { id: "claude-desktop", name: "Claude Desktop", wired: true, launchable: false, cli_path: null, config_path: "/Users/demo/Library/Application Support/Claude/claude_desktop_config.json" },
    { id: "cursor", name: "Cursor", wired: false, launchable: false, cli_path: null, config_path: null },
  ],
  engine_log: [
    "canongraph 0.3.0.dev0 — engine starting (profile: project-beacon)",
    "embedder: bge-small-en-v1.5 (onnx, int8) loaded in 412ms",
    "reranker: ms-marco-MiniLM-L-6 (onnx, int8) loaded in 188ms",
    "graph: kuzu ready — 150 entities, 311 relationships",
    "listening on 127.0.0.1:52817",
  ],
};

// strip generator-only fields
const docsOut = documents.map(({ sentences, ...d }) => d);

const write = (name, data) => writeFileSync(join(OUT, name), JSON.stringify(data, null, 0) + "\n");
write("graph.json", { entities, relationships });
write("documents.json", docsOut);
write("proposals.json", proposals);
write("topology.json", topology);
write("shell.json", shell);

const pending = proposals.filter((p) => p.status === "pending").length;
console.log(
  `fixtures: ${entities.length} entities (${new Set(entities.map((e) => e.type)).size} types), ` +
    `${relationships.length} relationships, ${docsOut.length} documents, ` +
    `${proposals.length} proposals (${pending} pending), ${docsOut.reduce((a, d) => a + d.chunks.length, 0)} chunks`,
);
