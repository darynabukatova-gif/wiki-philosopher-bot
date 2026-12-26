"""Manually reviewed sources for Phase 10A.7, not automated authority rankings."""

REVIEWED_ON = "2026-12-25"

# Each row is a human-reviewable assessment, not an instruction to write.
REVIEWS = {
    "Q365733": (
        "READY_FOR_REVIEWED_CORRECTION",
        "The Institut de France and a scholarly review of Daltroff's archival research explicitly correct 1809 to 1810. The English lead still says 1809 and gives a different death day; do not refresh that prose or promote an exact date in this change.",
        [
            ("Institut de France", "https://podcasts.institutdefrance.fr/emissions/en-colloque/adolphe-franck-juif-philosophe-liberal-dans-la-france-du-xixe-siecle", "New documents support 1810 rather than the traditional 1809."),
            ("Scholarly review of the Franck proceedings", "https://www.persee.fr/doc/rjuiv_0484-8616_2014_num_173_3_3144_t1_0464_0000_1", "Reports that Daltroff verified 1 December 1810."),
            ("Deutsche Biographie", "https://www.deutsche-biographie.de/118534637.html", "Supports 1810 and 1893, with death on 11 April rather than the preferred Wikidata claim's 13 April."),
        ],
    ),
    "Q120690617": (
        "READY_FOR_REVIEWED_CORRECTION",
        "The university profile verifies the philosopher's identity through his work on Plato. The directly checked DNB/GND authority supports 1979 for Alexander George Long. The old 1970 statement is unreferenced; the preferred exact day is imported from German Wikipedia and is not independently verified.",
        [
            ("University of St Andrews", "https://www.st-andrews.ac.uk/classics/people/agl10/", "Profile and bibliography match; the profile does not establish a birth date."),
            ("German National Library GND", "https://d-nb.info/gnd/1012634728/about/lds", "Lists Alexander George Long, born 1979, at year precision."),
        ],
    ),
    "Q579194": (
        "HISTORICAL_UNCERTAINTY",
        "Sources favour circa 1467 but the older 1469/70 chronology has a historical rationale. Retain the discrepancy and one-sided production display; do not turn either estimate into an exact birth date.",
        [
            ("Oxford DNB", "https://doi.org/10.1093/ref:odnb/17843", "Circa 1467–1550."),
            ("Glasgow scholarly chapter", "https://eprints.gla.ac.uk/4809/1/JohnMair00012.pdf", "Argues for 1467 over 1469."),
            ("Historical memoir", "https://electricscotland.com/history/other/johnmajor.pdf#page=9", "Argues for 1469–70 using a statement about his age."),
        ],
    ),
    "Q3383867": (
        "HOLD_CONFLICTING_SOURCES",
        "Both endpoints are disputed. BnF now gives 1590–1637, although its ID is cited on Wikidata for 1595 and 1635-05-29. Académie française supports 1595 and the Institut library supports 1635. A dated drowning or memorial record is needed before promoting the exact death day or choosing a birth year.",
        [
            ("BnF", "https://data.bnf.fr/ark:/12148/cb125272379", "1590–1637 in the current authority."),
            ("Académie française", "https://www.academie-francaise.fr/les-immortels/pierre-bardin?election=27-03-1634&fauteuil=29", "Birth in Rouen in 1595."),
            ("Bibliothèque de l’Institut", "https://www.bibliotheque-institutdefrance.fr/sites/default/files/fauteuil_29_-_amin_maalouf.pdf", "1595–1635; describes the drowning."),
        ],
    ),
    "Q2372894": (
        "READY_FOR_REVIEWED_CORRECTION",
        "BnF and SIEFAR support death in/about 1706, not an exact death day. The legacy 1715 predates exact-date enrichment; private commit 54fcef2 added 1715-06-09. Current Wikidata P570 has no reference. BnF matches René's niece, so no alternate identity for the 1715 date was established. Preserve the suspect upstream claim as evidence, not as the canonical conclusion.",
        [
            ("BnF", "https://catalogue.bnf.fr/ark:/12148/cb13311908s", "1637-12-12 at Elven; death 1706 at Rennes, no day asserted."),
            ("SIEFAR", "https://siefar.org/gb/personnage/catherine-descartes/", "Gives death in 1706; the historic Briquet notice describes it as approximate."),
            ("Stanford Encyclopedia of Philosophy", "https://plato.stanford.edu/entries/madeleine-scudery/notes.html", "Identifies René Descartes's niece, 1637–1706."),
        ],
    ),
    "Q5521657": (
        "POSSIBLE_ACTIVITY_DATE_MISINTERPRETATION",
        "Both life-year claims cite the same VIAF identifier, and the IUCAT authority heading calls the exact pair 205–212 years of activity. The English lead's circa 168–212 is not independent proof of birth or death. Treat both endpoints as non-displayable pending source review.",
        [
            ("Indiana University Libraries", "https://iucat.iu.edu/iub/5155911", "Catalogues the commentator Gao You as active 205–212."),
        ],
    ),
    "Q905827": (
        "POSSIBLE_ACTIVITY_DATE_MISINTERPRETATION",
        "Both retained claims are century-precision BCE anchors, while checked sources describe Diodorus of Tyre as a 2nd-century BCE philosopher active around 118–110 BCE rather than providing a birth/death lifespan. Suppress both sides pending source review.",
        [
            ("English Wikipedia", "https://en.wikipedia.org/wiki/Diodorus_of_Tyre", "Describes a 2nd-century BCE Peripatetic philosopher active around 118–110 BCE."),
            ("Attalus ancient sources index", "https://attalus.org/names/d/diodorus.html", "Lists Diodorus of Tyre as a 2nd-century BC Peripatetic."),
            ("Wikidata", "https://www.wikidata.org/wiki/Q905827", "Canonical identity and coarse claims."),
        ],
    ),
    "Q7263937": (
        "POSSIBLE_ACTIVITY_DATE_MISINTERPRETATION",
        "Both retained claims are century-precision BCE anchors. Checked sources describe Python of Aenus as floruit 4th-century BC and date an historical event around 360 BC, not birth and death; identity attribution also remains qualified. Suppress both sides pending source review.",
        [
            ("English Wikipedia", "https://en.wikipedia.org/wiki/Python_of_Aenus", "Describes floruit 4th-century BC and an event around 360 BC; warns of Python-of-Byzantium confusion."),
            ("Wikidata", "https://www.wikidata.org/wiki/Q7263937", "Canonical identity and coarse claims."),
        ],
    ),
    "Q7029868": (
        "HISTORICAL_UNCERTAINTY",
        "1500 is the serialized anchor of a century-precision claim, not an exact birth. Retained circa 1472 and the historical 1475 tradition differ. Keep approximation and do not infer a firm birth or death date.",
        [
            ("University of Otago", "https://www.otago.ac.nz/library/exhibitions/authorship/cabinet3-2.html", "Circa 1400–1475."),
            ("Catholic Encyclopedia", "https://www.catholic.com/encyclopedia/nicolas-dorbellis", "About 1400, death in 1475."),
            ("Wikidata P570 cited Czech authority", "https://aleph.nkp.cz/F/?func=find-c&local_base=aut&ccl_term=ica=ola2002158794", "Authority identifier attached to the circa-1472 claim; claim attribution, not an independently rechecked date."),
        ],
    ),
    "Q8008045": (
        "PRESENTATION_SAFETY_REQUIRED",
        "1765 already appears in the initial canonical database and legacy evaluation. Wikidata cites VIAF 54166121 for it, but the VIAF page returned 403. The English article mentions 1765 as a collected-works publication year, not a birth; that suggests a possible source mix-up, not a proved import chain. Oxford DNB supports 1705/6–1743, not one exact birth year.",
        [
            ("Oxford DNB", "https://academic.oup.com/oxford-dictionary-of-national-biography/reference/63486/reference-article-abstract/580042595?login=false", "1705/6–1743, Scottish freethinker."),
            ("English Wikipedia", "https://en.wikipedia.org/wiki/William_Dudgeon_(philosopher)", "Intro gives 1705/6–1743; bibliography narrative distinguishes the 1765 collected edition."),
        ],
    ),
}

# Approved for preview only; these expected values are not a write interface.
CANONICAL_PREVIEWS = {
    "Q365733": {"birth_year": (1809, 1810)},
    "Q120690617": {"birth_year": (1970, 1979)},
    "Q2372894": {"death_year": (1715, 1706), "death_date": ("1715-06-09", None)},
}
DISPLAY_PREVIEWS = {
    "Q5521657": ("birth", "death"),
    "Q8008045": ("birth",),
    "Q905827": ("birth", "death"),
    "Q7263937": ("birth", "death"),
}

# Phase 10A.8d reviewed display-only decisions.  These are applied only to new
# local presentation, never persisted as canonical date values or retroactively
# regenerated into frozen posting attempts.
REVIEWED_DISPLAY_OVERRIDES = {
    qid: {
        side: {
            "action": "suppress",
            "qid": qid,
            "reason": REVIEWS[qid][1],
            "source_urls": [item[1] for item in REVIEWS[qid][2]],
            "reviewed_at": "2026-12-26T00:00:00Z",
        }
        for side in sides
    }
    for qid, sides in DISPLAY_PREVIEWS.items()
}
