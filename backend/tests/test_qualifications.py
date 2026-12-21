"""Qualification coverage is independent of soft preferences and preferred skills."""

from app.db.models import ProfileClaim
from app.jobs import related
from app.jobs.extraction import merge
from app.jobs.schemas import ExtractedJob, ManualJob
from app.jobs.scoring import baseline
from app.resume.schemas import CandidateProfileUpdateRequest


def claim(uid, text, dates=None, category="role", context="Example", verified=True):
    return ProfileClaim(
        id=uid,
        claim_text=text,
        employer_or_context=context,
        category=category,
        date_range=dates,
        verified_by_user=verified,
    )


def job(required, preferred=(), **facts):
    return ExtractedJob(
        required_skills=required, preferred_skills=preferred, role_family=None, **facts
    )


def test_duration_uses_union_of_verified_relevant_months_per_alternative():
    requirement = "3+ years of experience with Python or Java"
    posting = job([requirement, "C++", "Rust"])
    profile = CandidateProfileUpdateRequest()
    evidence = [
        claim("a", "Python", "Jan 2020 - Dec 2021"),
        claim("b", "Python", "2020–2022"),
        claim("c", "JavaScript", "2015-2021"),
        claim("d", "Java", "2018-2019"),
        claim("e", "Python and Rust", "2016-2020", verified=False),
        claim("f", "No Rust experience", "2019-2023"),
        claim("g", "Built tools", context="C++ Developer"),
    ]
    result = baseline(posting, profile, evidence)
    assert result["required"] == {
        "matches": {"C++": ["g"]},
        "partial": {requirement: ["a", "b", "d"]},
        "gaps": ["Rust"],
        "ratio": 0.5,
    }
    assert result["qualification"] == 50
    evidence.append(claim("h", "Python", "2022-01 – 2022-12"))
    assert baseline(posting, profile, evidence)["required"]["matches"][requirement] == [
        "a",
        "b",
        "h",
    ]


def test_credential_alternative_and_alias_deduplication():
    degree = "Bachelor’s degree in Computer Science or equivalent experience"
    profile = CandidateProfileUpdateRequest(skill_aliases={"Postgres": ["PG", "PostgreSQL"]})
    evidence = [
        claim("a", "BSc in Computer Science", category="education"),
        claim("b", "PG", category="skill"),
    ]
    posting = job([degree, "PG", "2 years of PostgreSQL"], ["Postgres", "Java"])
    result = baseline(posting, profile, evidence)
    assert result["required"]["matches"] == {degree: ["a"]}
    assert result["required"]["partial"] == {"2 years of PostgreSQL": ["b"]}
    assert result["preferred"]["gaps"] == ["Java"]
    assert result["preferred"]["ratio"] == 0
    assert result["qualification"] == 75
    assert baseline(job([], ["PG"]), profile, evidence)["qualification"] is None


def test_soft_targets_never_change_required_coverage():
    profile = CandidateProfileUpdateRequest(
        preferences={
            "target_salary_min_cad": 100000,
            "target_salary_max_cad": 130000,
            "desired_seniority": ["senior"],
            "preferred_work_modes": ["hybrid"],
        }
    )
    evidence = [claim("a", "Python")]
    posting = job(
        ["Python"],
        ["SQL"],
        salary_min=95000,
        salary_max=120000,
        salary_currency="CAD",
        salary_period="year",
        seniority="senior",
        work_mode="hybrid",
    )
    good = baseline(posting, profile, evidence)
    assert good["practical"]["salary"] is True
    assert good["preferred"]["ratio"] == 0
    other = posting.model_copy(
        update={"seniority": "junior", "work_mode": "remote", "salary_max": 99000}
    )
    poor = baseline(other, profile, evidence)
    assert poor["practical"]["salary"] is False
    assert good["qualification"] == poor["qualification"] == 100
    assert good["preference_fit"] > poor["preference_fit"]
    for update in (
        {"salary_currency": "USD"},
        {"salary_period": "hour"},
        {"salary_currency": None},
    ):
        assert (
            baseline(posting.model_copy(update=update), profile, evidence)["practical"]["salary"]
            is None
        )


def test_merge_keeps_extracted_sites_and_one_salary_source():
    posting = ManualJob(title="Analyst", company="Example", description="Reports", salary_min=90000)
    extracted = job(
        [], locations=["Toronto"], salary_max=50, salary_currency="USD", salary_period="hour"
    )
    facts = merge(extracted, posting)
    assert facts.locations == ["Toronto"]
    assert facts.salary_min == 90000
    assert facts.salary_max is facts.salary_currency is facts.salary_period is None


def test_broader_skills_transfer_and_duration_are_scoring_only():
    review = "Reviewing code written by others"
    duration = "3 years of technical writing"
    posting = job(
        [
            "TypeScript ecosystem",
            review,
            "Frontend development",
            duration,
            "Security code reviews",
            "SQL",
        ]
    )
    evidence = [
        claim("a", "Maintained legacy .NET code bases", "2014-2024"),
        claim("b", "Built Angular apps with TypeScript and wrote manuals"),
        claim("c", "SQL"),
        claim("d", "Never used .NET or Python"),
    ]
    result = baseline(posting, CandidateProfileUpdateRequest(), evidence)
    related.apply(
        result,
        {
            review.lower(): dict(level="related", claim_id="a"),
            "typescript ecosystem": dict(level="covered", claim_id="b"),
            "frontend development": dict(level="transferable", claim_id="b"),
            "technical writing": dict(level="covered", claim_id="b"),
            "sql": dict(level="related", claim_id="a"),
        },
    )
    skills = result["required"]
    assert skills["matches"] == {"SQL": ["c"]}
    assert skills["gaps"] == ["Security code reviews"]
    assert skills["related"][duration]["credit"] == 0.5
    assert skills["related"][review]["credit"] == 0.5
    assert result["qualification"] == 62.5
    assert (
        baseline(job(["Python"]), CandidateProfileUpdateRequest(), evidence)["qualification"] == 0
    )


def test_inline_preference_never_reduces_required_credit():
    posting = merge(
        job(["Experience with cloud infrastructure concepts, preferably Azure"]),
        ManualJob(title="Engineer", company="Example", description="Cloud"),
    )
    assert posting.preferred_skills == ["Azure"]
    for provider, preferred in [("Google Cloud", 0), ("Azure", 1)]:
        result = baseline(
            posting,
            CandidateProfileUpdateRequest(),
            [claim("a", f"Provisioned {provider} networks")],
        )
        related.apply(
            result, {"cloud infrastructure concepts": dict(level="covered", claim_id="a")}
        )
        assert result["qualification"] == 100
        assert result["preferred"]["ratio"] == preferred


def test_trailing_years_and_negated_claims_cannot_supply_full_credit():
    profile = CandidateProfileUpdateRequest()
    claims = [claim("x", "I haven’t used Python", "2011-2022"), claim("y", "I didn't use Python")]
    for skill in ["Python (3+ years)", "Experience with Python for 3 years"]:
        result = baseline(job([skill]), profile, claims)
        assert result["required"]["gaps"] == [skill]
        related.apply(result, {"python": dict(level="covered", claim_id="z")})
        assert result["qualification"] == 50


def test_claim_body_allows_shared_words_but_excludes_full_name():
    assert related.safe("Google Cloud", {"John Cloud"}, [])
    assert not related.safe("John Cloud used this", {"John Cloud"}, [])


def test_preferred_alternative_and_duration_preserve_required_skills():
    posting = merge(
        job(
            [
                "SQL Server, or preferably PostgreSQL",
                "React, preferably 3+ years",
                "Cloud infrastructure, preferably with Azure",
            ]
        ),
        ManualJob(title="Engineer", company="Example", description="Build"),
    )
    result = baseline(
        posting,
        CandidateProfileUpdateRequest(),
        [
            claim("a", "Azure and SQL Server"),
            claim("b", "React"),
            claim("c", "Unrelated work", "2010-2020"),
        ],
    )
    assert result["required"]["gaps"] == ["Cloud infrastructure"]
    assert result["preferred"]["matches"] == {"Azure": ["a"]}
    assert result["preferred"]["partial"] == {"3 years of React": ["b"]}
    assert result["preferred"]["gaps"] == ["PostgreSQL"]


def test_preferred_years_preserve_the_minimum_and_share_the_skill():
    for skill in [
        "React (2 years minimum, 5 years preferred)",
        "React (minimum 2 years, 5 years preferred)",
        "2+ years of React, preferably 5+ years",
        "React (2 years), preferably 5 years",
    ]:
        posting = merge(
            job([skill]), ManualJob(title="Engineer", company="Example", description="Build")
        )
        assert posting.preferred_skills == ["5 years of React"]
        for dates, expected in [(None, (0.5, 0.5)), ("2019-2022", (1, 0.5)), ("2015-2021", (1, 1))]:
            result = baseline(
                posting, CandidateProfileUpdateRequest(), [claim("a", "React", dates)]
            )
            assert (result["required"]["ratio"], result["preferred"]["ratio"]) == expected


def test_full_stack_alternatives_and_examples_use_verified_evidence_once():
    role = "2+ years as a full stack developer"
    framework = "JS frameworks (e.g. React, Redux, Typescript, Material UI)"
    language = "Ruby(RoR), Javascript/Typescript, or Go"
    database = "relational databases like SQL and MySQL"
    posting = job([role, framework, language, database, "key-value stores"])
    evidence = [
        claim("role", "Full-stack software engineer"),
        claim("ui", "Built a React/TypeScript frontend"),
        claim("db", "Designed a SQL Server schema"),
        claim("other", "Redis and Go", verified=False),
    ]
    result = baseline(posting, CandidateProfileUpdateRequest(), evidence)
    assert result["required"] == {
        "matches": {framework: ["ui"], language: ["ui"], database: ["db"]},
        "partial": {role: ["role"]},
        "gaps": ["key-value stores"],
        "ratio": 0.7,
    }
    evidence[0].date_range = "2021-2023"
    assert baseline(posting, CandidateProfileUpdateRequest(), evidence)["qualification"] == 80


def test_category_evidence_is_directional_and_preserves_conjunctions():
    required = [
        "MySQL",
        "React",
        "JavaScript frameworks",
        "relational databases like SQL and MySQL and key-value stores",
        "Ruby, TypeScript and Go",
        "CI/CD",
    ]
    evidence = [claim("a", "SQL Server, TypeScript, CI, no React")]
    result = baseline(job(required), CandidateProfileUpdateRequest(), evidence)
    assert result["required"]["gaps"] == required


def test_framework_examples_do_not_exclude_other_frameworks_or_pool_language_years():
    framework = "JS frameworks (e.g. React or Angular)"
    language = "2 years of Ruby, JavaScript/TypeScript or Go"
    evidence = [
        claim("a", "Vue.js and TypeScript", "2020-2021"),
        claim("b", "Go", "2021-2022"),
    ]
    result = baseline(job([framework, language]), CandidateProfileUpdateRequest(), evidence)
    assert result["required"]["matches"] == {framework: ["a"]}
    assert result["required"]["partial"] == {language: ["a", "b"]}


def test_shared_role_suffix_does_not_make_a_discipline_a_role():
    role = "8+ years as an Engineering or Technical Program Manager"
    result = baseline(
        job([role]), CandidateProfileUpdateRequest(), [claim("a", "Engineering", "2010-2020")]
    )
    assert result["required"]["gaps"] == [role]
