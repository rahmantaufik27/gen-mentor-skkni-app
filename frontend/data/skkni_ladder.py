"""
Illustrative SKKNI career ladder for the onboarding "Career path" step
(pages/onboarding.py), the landing page (assets/landing.html keeps a copy
of the same list) and the admin console's read-only KKNI view.

Digital Product Development (DEV) functional area group, KKNI levels 2-9
(Kepmenaker No. 282/2016; BPSDM Komdigi's PON TIK 2025 occupational map).
Role names and their order per level come from that reference's Table 2.1:
68 roles in total.

Static/hardcoded, not modeled in Neo4j or Postgres. Only ACTIVE_LEVEL /
ACTIVE_ROLE has real content built today: the 6 SKKNI units under
Assistant Web Developer, served from Neo4j (see
utils/materials_api.py::get_all_units). Every other role is a preview a
learner can mark as their current role or their goal.
"""

ACTIVE_LEVEL = 4
ACTIVE_ROLE = "Assistant Web Developer"

LADDER = {
    2: ["Programmer Staff", "Multimedia Librarian Staff"],
    3: ["Junior Technical Support", "Junior Back-End Programmer", "Junior Information Management",
        "Junior Front-End Programmer", "Junior Mobile Computing"],
    4: [ACTIVE_ROLE, "Assistant Software Tester", "Mobile Computing Assistant",
        "Information Management Assistant", "Assistant Front-End Programmer", "Assistant Back-End Programmer",
        "Technical Support Assistant", "Assistant ERP Implementor", "ERP Team Assistant"],
    5: ["Associate Database Programmer", "Associate Programmer", "Associate Systems Programmer",
        "Associate Application Programmer", "Associate Mobile Programmer", "Associate Software Quality Tester",
        "Associate Mobile Computing", "Associate IT Asset", "Associate Management Information System",
        "Associate Interactive Engineer", "Associate Technical Analyst", "Associate ERP Analyst",
        "Associate ERP Deployment & Operation", "Associate ERP Decision Support Analyst",
        "Associate ERP Master Data Analyst", "Associate ERP Architect"],
    6: ["Mobile Programmer", "Programmer Supervisor", "Program Analyst", "Database Programmer", "Web Developer",
        "Application Programmer Supervisor", "Systems Programmer Supervisor", "Business Analyst",
        "Software QA Analyst", "Backend Developer", "Frontend Developer", "Mobile Programmer Supervisor",
        "Mobile Computing Supervisor", "System Analyst", "IT Support Supervisor", "Software System Developer",
        "Information Supervisor", "Multimedia Technical Supervisor", "ERP Officer",
        "Enterprise Resource Management Subject Matter Expert"],
    7: ["System Development Manager", "Software Engineering Manager", "Systems Software Manager",
        "Office Automation Applications Manager", "Applications Programming Manager", "Software Engineer Manager",
        "Full Stack Developer", "Software Engineer", "Software QA Engineer", "Requirements Engineer",
        "Information Architecture Manager", "IT Support Manager", "MIS Manager"],
    8: ["Lead Programmer"],
    9: ["Chief Business Applications Officer", "Chief Technology Officer"],
}

LEVELS = sorted(LADDER.keys())


def get_roles_for_level(level: int) -> list:
    """Role names available at a given SKKNI level (empty list if unknown)."""
    return LADDER.get(level, [])


def role_count_label(level: int) -> str:
    """'16 roles' / '1 role' - how a level is labelled until a role is picked on it."""
    n = len(LADDER.get(level, []))
    return f"{n} role" if n == 1 else f"{n} roles"
