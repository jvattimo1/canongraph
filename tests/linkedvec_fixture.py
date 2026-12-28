"""Invented documents and questions for the linked-project vector tests (cg109). Every name is made
up. LINKED holds (file, text, question in the document's own words, the same question paraphrased
with no rare word in common); HOME_DOCS/HOME_QS are the home project's."""

LINKED = [
 ("press.md", "Calder Works will shut its stamping line in Ostrava in March and move the output to the Brno site.",
  "When does Calder Works shut the stamping line in Ostrava?", "Which factory is closing a pressing operation, and where does production go?"),
 ("lease.md", "The Varga warehouse lease runs nine years with a break option after year five at a rent of 14 per square foot.",
  "How long does the Varga warehouse lease run?", "For how many years is the storage building rented and can the tenant leave early?"),
 ("churn.md", "Quillon Systems lost four of its twelve largest subscribers during 2024, mostly after the price rise.",
  "How many largest subscribers did Quillon Systems lose?", "How many big customers walked away from the software vendor after it charged more?"),
 ("tsa.md", "Halden Foods will provide payroll processing and help desk cover for eight months under a transition services agreement.",
  "What does Halden Foods provide under the transition services agreement?", "Which temporary back-office support is the former parent supplying after separation?"),
 ("pension.md", "The Brandt pension scheme carries a deficit of 21 million, to be paid over seven annual instalments.",
  "What is the Brandt pension scheme deficit?", "How big is the retirement fund shortfall and how is it being repaid?"),
 ("recall.md", "Norwick Devices recalled 3,200 thermostats after reports of overheating in the Kestrel model.",
  "How many Kestrel thermostats did Norwick Devices recall?", "Which heating controllers were withdrawn from sale because they got too hot?"),
 ("cyber.md", "An intrusion at Orsolo Logistics in June exposed driver records; the breach was contained within two days.",
  "What did the Orsolo Logistics intrusion expose?", "What happened when hackers got into the delivery company's systems?"),
 ("erp.md", "Maplewood will migrate from the legacy Sable ledger to a cloud finance suite by the end of the third quarter.",
  "When will Maplewood migrate from the Sable ledger?", "By when is the old bookkeeping software being replaced with a hosted accounting platform?"),
 ("union.md", "The Tarn plant workforce is covered by a collective agreement that expires in November and caps layoffs at forty.",
  "When does the Tarn collective agreement expire?", "Until when is the shop-floor staff protected by the labour contract, and how many dismissals are allowed?"),
 ("fx.md", "About 38 percent of Ibsen Marine revenue is billed in Norwegian krone, with no hedging in place.",
  "What share of Ibsen Marine revenue is billed in Norwegian krone?", "What portion of the shipbuilder's sales comes in a foreign currency, and is it protected against rate swings?"),
 ("env.md", "Soil sampling at the Wexcombe depot found hydrocarbon traces; remediation is estimated at 1.9 million.",
  "What did soil sampling at the Wexcombe depot find?", "What pollution was discovered in the ground at the site and what will the clean-up cost?"),
 ("earnout.md", "The Lindqvist purchase includes a deferred payment of 6 million, due if 2026 EBITDA exceeds 22 million.",
  "What is the Lindqvist deferred payment tied to?", "Which extra consideration to the seller depends on profit reaching a threshold?"),
 ("insure.md", "Property cover for the Ravenscar sites is placed with Alderney Mutual and renews each April with a 250,000 deductible.",
  "Who provides property cover for the Ravenscar sites?", "Which underwriter protects the buildings and when does the policy come up again?"),
 ("pricing.md", "Tessel Cloud moved from per-seat licences to usage-based billing in January, lifting average contract value by 11 percent.",
  "How did Tessel Cloud change its billing in January?", "What was altered about how the hosting provider charges clients and what did that do to deal size?"),
 ("hiring.md", "Hiring at Pemberton is frozen outside engineering until the integration milestone is reached.",
  "Where is hiring frozen at Pemberton?", "Which recruitment is on hold in the combined business, apart from technical staff?"),
 ("ip.md", "Fenwick Labs holds six patents on its cold-chain sensor, all expiring between 2033 and 2038.",
  "How many patents does Fenwick Labs hold on its cold-chain sensor?", "How much protected intellectual property covers the refrigerated tracking device and for how long?"),
 ("supplier.md", "Single-source resin from Dovedale accounts for 60 percent of Garrick packaging spend.",
  "How much of Garrick packaging spend is single-source resin from Dovedale?", "How dependent is the container maker on one vendor for plastic raw material?"),
 ("capex.md", "Capital spending at Yarrow Mills is planned at 9 million next year, mostly for a new drying kiln.",
  "What is planned capital spending at Yarrow Mills?", "How much will the lumber processor invest in equipment next year and on what?"),
 ("lawsuit.md", "A former distributor sued Belmont Tools in Leeds for wrongful termination, claiming damages of 3.4 million.",
  "Who sued Belmont Tools in Leeds?", "Which ex-reseller is taking the hardware maker to court over being dropped?"),
 ("integration.md", "Combining the Oakhurst and Penrose billing teams is expected to save 1.2 million a year from 2027.",
  "How much will combining the Oakhurst and Penrose billing teams save?", "What annual saving is expected from merging two invoicing departments?"),
 ("d1.md", "The annual offsite for the Linnet group is held each September in a lakeside hotel with a catered dinner.", "", ""),
 ("d2.md", "Office cleaning at the Marlowe campus is outsourced and the contract renews every two years.", "", ""),
 ("d3.md", "The Tamsin canteen serves around four hundred lunches a day and closes on public holidays.", "", ""),
 ("d4.md", "Visitor parking at the Ellerby site is limited to two hours and monitored by number plate cameras.", "", ""),
 ("d5.md", "The Corbin intranet is refreshed each spring with a new colour scheme and an updated staff directory.", "", ""),
 ("d6.md", "Fire drills at the Quennell building take place quarterly, led by the facilities manager.", "", ""),
 ("d7.md", "The Rydal newsletter goes out on the first Monday of the month and covers birthdays and awards.", "", ""),
 ("d8.md", "A bike shelter and shower room were added to the Hollin office in the last refurbishment.", "", ""),
 ("d9.md", "The Sedgwick coffee machines are serviced monthly by an outside supplier under a small contract.", "", ""),
 ("d10.md", "Staff at the Aldous branch receive a gift voucher after five years of service.", "", ""),
]

HOME_DOCS = [
 ("h_roadmap.md", "The Harbor separation programme has three workstreams: payroll, hosting and the service desk."),
 ("h_budget.md", "The Harbor one-time separation budget is 18 million, of which 7 million is contingency."),
 ("h_staff.md", "About 420 employees transfer with the Harbor carve-out; 35 remain with the seller."),
 ("h_cloud.md", "Hosting for Harbor runs on two cloud regions and costs roughly 310,000 a month."),
 ("h_legal.md", "The Harbor sale agreement has a twelve-month non-compete covering the Nordic region."),
 ("h_sites.md", "Harbor operates nine depots; the Gdansk depot is the largest with 120 staff."),
 ("h_risk.md", "The top Harbor separation risk is delayed data migration from the shared payroll system."),
 ("h_vendor.md", "Harbor keeps its freight software vendor, Zinnia, on a three-year renewal."),
 ("h_tax.md", "A tax clearance for the Harbor transfer is expected from the authority in the second quarter."),
 ("h_brand.md", "Harbor will stop using the former parent brand six months after closing."),
]
HOME_QS = ["What are the three Harbor workstreams?", "How big is the Harbor separation budget?",
           "How many employees transfer with Harbor?", "What does Harbor hosting cost a month?",
           "How long is the Harbor non-compete?", "How many depots does Harbor operate?",
           "What is the top Harbor separation risk?", "Which freight vendor does Harbor keep?",
           "When is the Harbor tax clearance expected?", "When does Harbor drop the old brand?",
           "Which staff stay with the seller of Harbor?", "How much of the Harbor budget is contingency?",
           "Where is the largest Harbor depot?", "How many cloud regions does Harbor use?",
           "Which region does the Harbor non-compete cover?", "What payroll risk affects the Harbor separation?",
           "How long is the Zinnia renewal for Harbor?", "Which authority clears the Harbor tax?",
           "What services does the Harbor programme cover?", "How many Gdansk depot staff does Harbor have?"]


def build(tmp_path, monkeypatch, linked_name="addon", home_name="harbor"):
    """Create the home and linked projects through the real engine (real embedder), link them, and
    leave `home_name` active. Returns the server module."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_MIRROR", "CG_LINKED_VECTOR",
              "CG_LINKED_VECTOR_MAX"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    from canongraph import cards as C, profile as P
    import canongraph.server as Srv
    for n, docs in ((linked_name, [(f, t) for f, t, _a, _b in LINKED]), (home_name, HOME_DOCS)):
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
        P.set_active_profile(n)
        Srv._reset_backend()
        for f, t in docs:
            Srv.ingest_document(f, t, source=f)
    C.link(home_name, linked_name)
    P.set_active_profile(home_name)
    Srv._reset_backend()
    return Srv
