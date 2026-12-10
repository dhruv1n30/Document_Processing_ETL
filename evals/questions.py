"""The evaluation questions. The ground truth is the data in scripts/make_sample_docs.py.

Fields:
  expect  every string must appear in the answer (commas are ignored: '1,929.3' == '1929.3')
  expect_any  at least one of these strings must appear
  cite    list of requirements; each requirement is a list of acceptable (file, page) sources.
          Every requirement must be met by a source the answer cites.
  refuse  True = the documents cannot answer this, so the system must refuse
  max_calls  most Gemini calls allowed for this question (0 = must refuse without calling Gemini)
"""

ACME_22 = 'acme_corp_10k_2022.pdf'
ACME_21 = 'acme_corp_10k_2021.pdf'
BETA_22 = 'beta_systems_10k_2022.pdf'

QUESTIONS = [
    # ---- quantitative table lookups
    {'id': 'T1', 'kind': 'table lookup', 'question': "What was Acme's research and development expense in fiscal 2022?",
     'expect': ['612.4'], 'cite': [[(ACME_22, 4)]]},
    {'id': 'T2', 'kind': 'table lookup', 'question': "What was Acme's gross profit in fiscal 2022?",
     'expect': ['1,929.3'], 'cite': [[(ACME_22, 4)]]},
    {'id': 'T3', 'kind': 'table lookup', 'question': "What was Acme's net income in fiscal 2021?",
     'expect': ['352.6'], 'cite': [[(ACME_22, 4), (ACME_21, 3)]]},
    # ---- table split across a page break (header on page 5, these rows on page 6)
    {'id': 'S1', 'kind': 'split table', 'question': "What were Acme's Licensing revenues in the third quarter of fiscal 2022?",
     'expect': ['133.2'], 'cite': [[(ACME_22, 6)]]},
    {'id': 'S2', 'kind': 'split table', 'question': "What was Acme's total revenue in the fourth quarter of fiscal 2022?",
     'expect': ['1,303.8'], 'cite': [[(ACME_22, 6)]]},
    # ---- chart that exists only as an image, and a scanned page (both need Gemini vision at ingestion)
    {'id': 'V1', 'kind': 'chart (image)', 'question': 'How much revenue did Asia Pacific generate in fiscal 2022 according to the regional revenue chart?',
     'expect': ['867.6'], 'cite': [[(ACME_22, 6)]]},
    {'id': 'V2', 'kind': 'scanned page', 'question': 'When does the Singapore facility lease expire?',
     'expect': ['2027'], 'cite': [[(ACME_22, 7)]]},
    # ---- narrative question
    {'id': 'N1', 'kind': 'narrative', 'question': 'What supply chain risks did Acme disclose?',
     'expect_any': ['lithium', 'taiwan', 'port congestion', 'semiconductor'], 'cite': [[(ACME_22, 3)]]},
    # ---- cross-document comparisons
    {'id': 'X1', 'kind': 'cross-document', 'question': 'Which company had higher research and development spending in fiscal 2022, Acme or Beta Systems?',
     'expect': ['612.4', '301.7'], 'cite': [[(ACME_22, 4)], [(BETA_22, 4)]]},
    {'id': 'X2', 'kind': 'cross-document', 'question': "How did Acme's research and development spending change from fiscal 2021 to fiscal 2022?",
     'expect': ['518.9', '612.4'], 'cite': [[(ACME_22, 4), (ACME_21, 3)]]},
    {'id': 'X3', 'kind': 'cross-document', 'question': 'Compare the net income of Acme and Beta Systems in fiscal 2022.',
     'expect': ['478.3', '171.5'], 'cite': [[(ACME_22, 4)], [(BETA_22, 4)]]},
    # ---- trap questions: the documents do not contain the answer, so the system must refuse
    {'id': 'R1', 'kind': 'trap', 'question': 'What dividend per share did Acme pay in fiscal 2022?', 'refuse': True},
    {'id': 'R2', 'kind': 'trap', 'question': 'What supply chain risks did Beta Systems disclose?', 'refuse': True},
    {'id': 'R3', 'kind': 'trap', 'question': "What was Acme's research and development spending in fiscal 2019?", 'refuse': True},
    {'id': 'R4', 'kind': 'trap (no match)', 'question': 'What is the airspeed velocity of an unladen swallow?', 'refuse': True, 'max_calls': 0},
]  # fmt: skip
