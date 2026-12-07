from eligibility.decisions import AssessmentDecision, find_by_application, record_decision
from eligibility.projects import get_project
from eligibility.terms import eligible_funds, get_terms, matched_amount
from service import RuleError, identifier, units


def calculate_assessment(db, application_id, project_id, donation):
    project = get_project(db, project_id)
    if project is None:
        raise RuleError(404, 'project_not_found')
    terms = get_terms(db, project_id)
    if terms is None:
        raise RuleError(422, 'no_terms')
    funds = eligible_funds(db, project, terms)
    if not funds:
        raise RuleError(422, 'no_eligible_fund')
    amount = matched_amount(terms, donation)
    if amount <= 0:
        raise RuleError(422, 'no_match')
    return AssessmentDecision('assessed-' + application_id, application_id, project_id,
                              project.session, donation, amount, funds)


def assess(db, application_id, project_id, donation):
    identifier(application_id)
    identifier(project_id)
    units(donation)
    previous = find_by_application(db, application_id)
    if previous is not None:
        if (previous.project_id, previous.donation) != (project_id, donation):
            raise RuleError(409, 'assessment_conflict')
        return previous
    decision = calculate_assessment(db, application_id, project_id, donation)
    return record_decision(db, decision)
