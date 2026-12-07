"""Word lists of the topic extractor (app/topics/extractor.py): English course text, closed lists only.

Every list is general English or general academic usage, not tuned to one course. A word that is a noun
in course text (energy flow, percent yield, induced fit, genetic cross, lead the metal) is never listed
as a verb, so it can still end a topic name.
"""

# Closed-class words (AI-1's retrieval list) plus discourse and course-structure words that are never topics.
STOP = frozenset("""
a an the and or but if then else of to in on at by for with from into onto over under about as is are was were
be been being am do does did done doing have has had having it its it's this that these those there here
which who whom whose what when where why how not no nor so than too very can could should would may might
must shall will just also only both each few more most other some such own same any all i you he she we they
me him her us them my your his our their yes ve ll re s t d m o y
although though while whereas because since unless until upon via per among amongst between within without
through throughout during before after above below across along around against toward towards beside besides
however therefore thus hence moreover furthermore instead rather often usually sometimes always never generally
typically mostly mainly especially roughly about approximately almost nearly much many several various certain
first second third last next new old one two three four five six seven eight nine ten
called known named termed referred example examples e.g i.e etc figure fig table chapter lecture section page
slide slides part parts unit units introduction overview summary conclusion review notes note see also
older newer younger larger smaller bigger higher greater fewer less least best worst better worse
""".split())

# Words that are never a topic on their own (they still occur inside one: "reaction rate", "cell type").
GENERIC = frozenset("""
way ways thing things kind kinds type types form forms number numbers amount amounts level levels result
results process processes example case cases fact facts idea ideas point points area areas part parts side
order use uses time times lot lots set sets group groups term terms step steps method methods value values
system systems structure structures function functions role roles effect effects change changes state states
history background mechanism mechanisms origin origins application applications definition definitions
property properties discussion characteristics feature features
""".split())

# Verbs that open a predicate in academic prose. Words that are mostly nouns in course text (function,
# structure, bond, charge, state, transport, process, release, flow, yield, work, ...) are deliberately not listed.
VERBS = """
accept accumulate achieve act add adjust affect aid allow alter analyse analyze appear apply argue arise
assume attach attract avoid become begin believe belong bind block break bring build calculate carry catch
cause choose claim classify cleave close collect combine come compare compete complete compose comprise
concern conclude conduct connect consider consist constitute consume contain continue contribute convert copy
correspond create decide decline define degrade deliver demonstrate depend derive describe destroy determine
develop differ diffuse digest direct discover display dissolve distinguish divide drive eat emerge enable
encode encounter end enter establish estimate evaluate examine exceed exchange exist expand expect explain
express extend fall fill find fix fold follow forbid gain generate get give go grow happen help hold identify
illustrate imply include incorporate indicate inhibit insert interact involve join keep lack learn leave let
lie link live look lose lower maintain make meet modify move need note observe obtain occur offer open operate
originate pass perform permit place play possess predict prefer prepare present prevent produce promote
propose protect prove provide pull push put raise reach react read receive recognize reduce refer reflect
regulate relate rely remain remove repeat replace represent require reside resist respond return reveal run
say see seem select send separate serve share show shrink sit slow sort specify store speed split spread stand
start stay stimulate stop study suggest supply support surround synthesize take tell tend think travel treat
trigger turn undergo understand use vary want write
""".split()

# Head-final adjectives: a candidate never ends in one ("selectively permeable", "eukaryotic").
ADJ_SUFFIX = ("ous", "ive", "able", "ible", "ful", "less", "ic", "ical", "ary", "ent", "ant")
ADJ_NOUNS = frozenset("""
logic topic clinic graphic mechanic music tunic arsenic acid potential student agent gradient solvent nutrient
constant component element equivalent percent current content cement environment experiment segment
fragment ferment pigment sediment treatment movement argument instrument assessment development
measurement equipment adjustment attachment enzyme reactant oxidant reductant antioxidant mutant variant
plant ant elephant pollutant catalyst coefficient deficient recipient patient quotient dictionary library
boundary summary secretary vocabulary capillary artery anniversary inventory glossary salary
estuary objective adjective detective explosive additive preservative derivative alternative relative
representative native sedative laxative diuretic antibiotic alcoholic republic topical
""".split())

AFTER_VERB = frozenset("""that the a an to its their how whether when if this these those with roughly about
approximately almost nearly only also often usually mainly mostly typically generally""".split())
DEFINING = frozenset("is are was were refers means describes denotes".split())
NAMING = frozenset("called termed named".split())
PARTICIPLES = frozenset("""
made found known given seen shown taken held built bound broken driven done kept left lost met paid put read
run said sent set spent split spread struck taught told thought understood won written chosen drawn eaten
fallen forgotten frozen grown hidden ridden risen shaken stolen sworn thrown torn worn woven
""".split())
IRREGULAR_PLURALS = {
    "mitochondria": "mitochondrion", "bacteria": "bacterium", "nuclei": "nucleus", "cristae": "crista",
    "stomata": "stoma", "phenomena": "phenomenon", "criteria": "criterion", "media": "medium",
    "fungi": "fungus", "algae": "alga", "larvae": "larva", "vertebrae": "vertebra", "hypotheses": "hypothesis",
    "analyses": "analysis", "syntheses": "synthesis", "matrices": "matrix", "vertices": "vertex",
    "indices": "index", "appendices": "appendix", "loci": "locus", "genera": "genus", "spectra": "spectrum",
    "quanta": "quantum", "maxima": "maximum", "minima": "minimum", "foci": "focus", "radii": "radius",
    "stimuli": "stimulus", "cacti": "cactus", "ova": "ovum", "nebulae": "nebula", "formulae": "formula",
    "antennae": "antenna", "theses": "thesis", "axes": "axis", "crises": "crisis", "diagnoses": "diagnosis",
    "mitoses": "mitosis", "meioses": "meiosis", "species": "species", "series": "series",
}
ED_NOUNS = frozenset("seed speed need feed breed reed creed shed sled bed weed bleed steed".split())
S_NOT_INFLECTED = ("ss", "us", "is", "as", "os", "ics", "ys")
S_NOUNS = frozenset("species series news lens means mumps measles diabetes".split())
