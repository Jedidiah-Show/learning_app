"""Course pages and learner preferences."""

import json
from datetime import datetime, timezone
from urllib.parse import urlsplit

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify,
                   redirect, render_template, request, url_for)
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError
from app import db
from app.curriculum import curriculum, get_lesson
from app.ml_pathway import PATHWAY_ID, machine_learning_pathway
from app.ml_pathway import get_machine_learning_lesson, machine_learning_lessons
from app.ml_pathway import machine_learning_lesson_is_open, ml_pathway_overview
from app.ml_pathway import ml_module_progress
from app.ml_pathway import ml_pathway_pacing, record_pathway_review
from app.foundations_pathway import (
    get_shared_foundations_lesson, foundation_lesson_is_open, foundation_module_of_lesson,
    foundation_completed_lesson_ids, mark_foundation_lesson_complete,
    shared_foundations_lessons,
)
from app.learning import (
    completed_lesson_ids, completed_project_modules, course_progress,
    lesson_is_available, monthly_milestone_progress, user_track,
)
from app.course_data import SETUP_CHECKS, TRACKS, track_label
from app.google_calendar import GoogleAuthorizationError, GoogleCalendarError
from app.integrations import database_status
from app.models import (CalendarEvent, LessonBookmark, LessonNote, LessonCompletion,
                        CoursePlan, CourseProject, MLSpecializationLessonCompletion,
                        MLSpecializationProject, Quiz, QuizResult, ReviewItem,
                        StudySession, SupportRequest)
from app.user_preferences import get_effective_config_for_user, get_user_preferences, set_user_preferences
from app.request_data import get_json_object
from app.services.lesson_state import learner_today, stored_setup_checks

main_bp = Blueprint('main', __name__)


def _scoped_lesson(destination, lesson_id):
    """Resolve a progress pointer against the learner's own lesson catalogue.

    ``course_progress`` returns an id from the learner's pathway, which for an
    ML learner is an ``mle.*`` id absent from the AI curriculum.  Looking it up
    with the AI-only ``get_lesson`` used to leave the dashboard and lesson list
    without a "continue" lesson (and without a module caption).
    """
    if not lesson_id:
        return None
    from app.pathway_scope import lesson_by_id

    lesson = lesson_by_id(destination, lesson_id)
    if lesson is None:
        # course_progress() returns ids from the shared/bundled curriculum
        # (e.g. ``0.01``), which are absent from a specialization-only catalog.
        lesson = lesson_by_id('shared-foundations', lesson_id)
    if lesson is None:
        # Legacy pointers can still reference the bundled curriculum even for
        # an ML learner; resolve them without tagging them as ML content.
        lesson = get_lesson(lesson_id)
    if lesson is None and str(lesson_id).startswith('mle.'):
        lesson = get_machine_learning_lesson(lesson_id)
        if lesson is not None:
            lesson = {**lesson, 'source': 'ml'}
    return lesson


def _lesson_href(lesson):
    """Catalogue-correct link for a lesson row, including ML pathway rows."""
    if not lesson:
        return None
    from app.pathway_scope import lesson_href

    return lesson_href(lesson, lesson['id'])


def _template_url_for(endpoint, **values):
    """Template-scoped ``url_for`` that sends ``mle.*`` links to the pathway.

    The shared catalog templates historically link every lesson through
    ``main.lesson_detail``.  The lesson lookup now yields real ML lessons, so
    their links must resolve to the ML lesson route instead.
    """
    if (endpoint == 'main.lesson_detail'
            and str(values.get('lesson_id') or '').startswith('mle.')):
        return url_for('main.machine_learning_lesson',
                       lesson_id=values['lesson_id'])
    return url_for(endpoint, **values)


from app.services.search_index import (  # noqa: E402
    lesson_search_index as _lesson_search_index,
    pathway_search_index as _pathway_search_index,
)



@main_bp.route('/uploads/<path:filename>')
@login_required
def uploaded_file(filename):
    from app.storage import StorageError, get_storage
    try:
        data, content_type = get_storage().read(filename)
    except FileNotFoundError:
        abort(404)
    except StorageError:
        current_app.logger.exception('Could not read stored upload')
        abort(404)
    response = Response(data, mimetype=content_type)
    response.headers['Cache-Control'] = 'private, no-cache, max-age=0'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def _deployment_commit():
    from app.version import _deployment_commit as commit
    value = commit()
    return value[:7] if value else None


@main_bp.route('/healthz')
def healthz():
    """Liveness check: no database or external calls."""
    from app.version import APP_VERSION
    response = jsonify({
        'status': 'ok',
        'commit': _deployment_commit(),
        'version': APP_VERSION,
    })
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Health-Status'] = 'ok'
    return response, 200


@main_bp.route('/readyz')
def readyz():
    """Readiness check: verifies the database schema and reports safe ops status."""
    database = database_status()
    from app.version import APP_VERSION
    ops = {}
    try:
        from datetime import timedelta
        from app.models import (
            AIBackgroundJob, JudgeWorkerHeartbeat, ServiceHeartbeat, utcnow,
        )
        now = utcnow()
        stale_before = now - timedelta(minutes=5)
        ops = {
            'ai_jobs': {
                'queued': AIBackgroundJob.query.filter_by(status='queued').count(),
                'running': AIBackgroundJob.query.filter_by(status='running').count(),
                'failed': AIBackgroundJob.query.filter_by(status='failed').count(),
            },
            'judge_workers': {
                'total': JudgeWorkerHeartbeat.query.count(),
                'stale': JudgeWorkerHeartbeat.query.filter(
                    JudgeWorkerHeartbeat.last_seen_at < stale_before
                ).count(),
            },
            'service_heartbeats': {
                'total': ServiceHeartbeat.query.count(),
                'stale': ServiceHeartbeat.query.filter(
                    ServiceHeartbeat.last_seen_at < stale_before
                ).count(),
            },
        }
        alerts = []
        if ops['ai_jobs']['failed'] > 0:
            alerts.append('ai_jobs_failed')
        if ops['judge_workers']['stale'] > 0:
            alerts.append('judge_workers_stale')
        if ops['service_heartbeats']['stale'] > 0:
            alerts.append('service_heartbeats_stale')
        ops['alerts'] = alerts
        if alerts:
            try:
                from app.core.alerting import send_ops_alert
                for alert_type in alerts:
                    send_ops_alert({'type': alert_type, 'source': 'readyz', 'ops': ops})
            except Exception:
                pass
    except Exception:
        ops = {'error': 'unavailable'}
    response = jsonify({
        'status': 'ok' if database['ok'] else 'degraded',
        'commit': _deployment_commit(),
        'version': APP_VERSION,
        'database': {
            'ok': database['ok'],
            'revision': database['current_revision'],
            'head_revision': database.get('head_revision'),
            'migration_current': database.get('migration_current', True),
            'missing_tables': database['missing_tables'],
            'missing_columns': database.get('missing_columns', []),
        },
        'ops': ops,
    })
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Health-Status'] = 'ok' if database['ok'] else 'degraded'
    return response, 200 if database['ok'] else 503


@main_bp.route('/version')
def version():
    """Safe release diagnostics: version and deployment identity only.

    Never exposes secrets, connection strings or internal configuration.
    """
    from app.version import release_metadata
    response = jsonify(release_metadata())
    response.headers['Cache-Control'] = 'no-store'
    return response, 200


@main_bp.route('/api/mastery/graph')
@login_required
def mastery_graph():
    domain = request.args.get('domain')
    from app.services.concept_graph import build_graph
    from app.curriculum_registry import DOMAIN_IDS
    if domain and domain not in DOMAIN_IDS:
        return jsonify({'error': f'Unknown domain {domain!r}; expected one of {DOMAIN_IDS}'}), 400
    graph = build_graph(domain)
    return jsonify({'domain': domain, **graph}), 200


@main_bp.route('/mastery')
@login_required
def mastery_dashboard():
    """Concept-level mastery overview derived from authoritative evidence."""
    from app.services.mastery import (
        concept_mastery, domain_summary, strongest_concepts, weakest_concepts,
    )
    from app.services.recommendations import recommend, due_reviews
    from app.models import SkillVerification
    items = concept_mastery(current_user.id)
    by_domain = {}
    for item in items:
        by_domain.setdefault(item['domain'], []).append(item)
    recent_events = (
        SkillVerification.query.filter_by(user_id=current_user.id)
        .order_by(SkillVerification.created_at.desc())
        .limit(10)
        .all()
    )
    return render_template(
        'mastery.html',
        summary=domain_summary(current_user.id),
        by_domain=by_domain,
        strengths=strongest_concepts(current_user.id, limit=6),
        weak_areas=weakest_concepts(current_user.id, limit=6),
        recommendations=recommend(current_user.id, limit=5),
        due_review_count=len(due_reviews(current_user.id)),
        recent_events=recent_events,
        state_order=[
            'not_introduced', 'introduced', 'practising', 'developing',
            'proficient', 'mastered', 'needs_review',
        ],
    )


@main_bp.route('/search')
@login_required
def search():
    from app.pathway_scope import course_modules, destination_for, is_ml
    query = request.args.get('q', '').strip().lower()[:100]
    module_filter = request.args.get('module', '').strip()
    bookmarked_only = request.args.get('bookmarked') == '1'
    destination = destination_for(current_user)
    # Both the module filter and the index follow the pathway: an ML learner
    # searches the foundation plus their pathway, never the AI continuation.
    modules = course_modules(destination)
    index = list(_lesson_search_index())
    if is_ml(destination):
        index.extend(_pathway_search_index())
    bookmarked_ids = None
    if bookmarked_only:
        from app.models import LessonBookmark
        bookmarked_ids = {
            lesson_id for (lesson_id,) in db.session.query(
                LessonBookmark.lesson_id
            ).filter_by(user_id=current_user.id).all()
        }
        index = [
            entry for entry in index if entry[0]['id'] in bookmarked_ids
        ]
    if not query:
        # A bookmarked-only filter with no query lists the saved lessons.
        if bookmarked_only:
            results = []
            for lesson, _text, _searchable in index:
                if module_filter and lesson.get('module_id') != module_filter:
                    continue
                results.append({
                    'id': lesson['id'],
                    'title': lesson['title'],
                    'module': lesson.get('_module', {}).get('title') or lesson.get('module_title'),
                    'module_number': lesson.get('_module', {}).get('number') or lesson.get('module_number'),
                    'ordinal': lesson.get('_ordinal'),
                    'module_id': lesson.get('module_id'),
                    'source': lesson.get('source'),
                    'snippet': ' '.join(str(lesson.get('goal') or '').split()),
                })
                if len(results) >= 50:
                    break
            return render_template('search.html', query='', results=results,
                                   modules=modules, module_filter=module_filter,
                                   bookmarked_only=True)
        return render_template('search.html', query='', results=[],
                               modules=modules, module_filter=module_filter,
                               bookmarked_only=False)
    results = []
    for lesson, text, searchable in index:
        if module_filter and lesson.get('module_id') != module_filter:
            continue
        if query in searchable:
            match_at = searchable.find(query)
            snippet_text = ' '.join(text[max(0, match_at - 65):match_at + len(query) + 100].split())
            results.append({
                'id': lesson['id'],
                'title': lesson['title'],
                'module': lesson.get('_module', {}).get('title') or lesson.get('module_title'),
                'module_number': lesson.get('_module', {}).get('number') or lesson.get('module_number'),
                'ordinal': lesson.get('_ordinal'),
                'module_id': lesson.get('module_id'),
                'source': lesson.get('source'),
                'snippet': ('…' if match_at > 65 else '') + snippet_text + ('…' if match_at + len(query) + 100 < len(text) else ''),
            })
        if len(results) >= 50:
            break
    return render_template('search.html', query=query, results=results,
                           modules=modules, module_filter=module_filter,
                           bookmarked_only=bookmarked_only)


@main_bp.route('/api/search')
@login_required
def search_api():
    """JSON counterpart to /search: powers the ⌘/Ctrl+K command palette."""
    from app.pathway_scope import destination_for, is_ml
    from flask import url_for
    query = request.args.get('q', '').strip().lower()[:100]
    try:
        limit = min(max(int(request.args.get('limit', 8)), 1), 12)
    except (TypeError, ValueError):
        limit = 8
    if len(query) < 2:
        return jsonify({'results': []})
    destination = destination_for(current_user)
    index = list(_lesson_search_index())
    if is_ml(destination):
        index.extend(_pathway_search_index())
    results = []
    for lesson, _text, searchable in index:
        if query in searchable:
            module = lesson.get('_module') or {}
            source = lesson.get('source')
            if source == 'ml':
                url = url_for('main.machine_learning_lesson', lesson_id=lesson['id'])
            else:
                url = url_for('main.lesson_detail', lesson_id=lesson['id'])
            results.append({
                'id': lesson['id'],
                'title': lesson['title'],
                'module_number': module.get('number') or lesson.get('module_number'),
                'ordinal': lesson.get('_ordinal'),
                'badge': module.get('badge') or lesson.get('badge'),
                'source': source,
                'url': url,
            })
        if len(results) >= limit:
            break
    return jsonify({'results': results})


@main_bp.route('/')
@login_required
def index():
    from app.pathway_scope import destination_for, get_user_course_plan
    from app import current_review_due_count

    try:
        # Read each completion set once and share it with every consumer below;
        # the dashboard previously re-ran the same queries several times over.
        completed_ids = completed_lesson_ids(current_user)
        completed_project_ids = completed_project_modules(current_user)
        progress = course_progress(
            current_user, completed=completed_ids,
            completed_projects=completed_project_ids,
        )
        config = get_effective_config_for_user(current_user)
        setup_checks = SETUP_CHECKS
        setup_states = stored_setup_checks(current_user)
        setup_done = sum(1 for check in setup_checks if setup_states.get(check['id']))
        plan = get_user_course_plan(current_user.id)
        onboarding_complete = bool(
            plan and plan.skill_level and plan.weekly_hours
        )
        # The explicit destination (or None for undecided) is passed through
        # as-is so the brand, nav ordering, and chooser read the same value
        # on every page.
        pathway_destination = destination_for(current_user.id)
        # Seed the per-request value the nav shell reads for g caching.
        g.pathway_destination = pathway_destination
        # An ML destination's curriculum is fully independent; AI Engineering
        # modules never appear in its grid, totals, or completion claims.
        # course_progress() is already scoped to the learner's own pathway,
        # so no re-scoping is needed here.
        # Derived after the swap above: an ML learner's "continue" pointers must
        # come from their own curriculum, never from an AI lesson.
        next_lesson = _scoped_lesson(pathway_destination, progress['next_lesson_id'])
        next_lesson_url = _lesson_href(next_lesson)
        next_is_foundation = bool(
            next_lesson and str(next_lesson.get('id', '')).startswith('sf.')
        )
        next_project = progress['next_action'] if progress['next_action'] and progress['next_action']['type'] == 'project' else None
        next_module_id = None
        if progress.get('next_action'):
            action = progress['next_action']
            if action['type'] == 'project':
                next_module_id = action.get('module_id')
            elif action.get('lesson_id'):
                focused = _scoped_lesson(pathway_destination, action['lesson_id'])
                next_module_id = focused.get('module_id') if focused else None
        due_reviews = current_review_due_count()
        module_states = {}
        for module in progress['modules']:
            if (
                module['project_completed']
                and module['completed_lessons'] == module['total_lessons']
            ):
                module_states[module['id']] = 'complete'
            elif module['id'] == next_module_id:
                module_states[module['id']] = (
                    'project'
                    if module['completed_lessons'] == module['total_lessons']
                    else 'current'
                )
            else:
                module_states[module['id']] = 'locked'
        # A failure in the optional pathway summary must not blank the whole
        # dashboard; the course card simply hides when the data is absent.
        try:
            ml_overview = ml_pathway_overview(current_user.id)
        except Exception:
            current_app.logger.exception('ML pathway overview failed')
            ml_overview = None
        pathway_comparison = None
        if ml_overview:
            from app.pathway_scope import ai_specialization_modules
            ai_lessons = [
                lesson for module in ai_specialization_modules()
                for lesson in module['lessons']
            ]
            pathway_comparison = {
                'ai': {
                    'completed': sum(
                        lesson['id'] in completed_ids for lesson in ai_lessons
                    ),
                    'total': len(ai_lessons),
                },
                'ml': {
                    'completed': ml_overview['completed_lessons'],
                    'total': ml_overview['total_lessons'],
                },
            }
        # Lean read for the streak-triggered leaderboard nudge: just the flag.
        # Assumed opted in when the plan row is unreadable so we never nag
        # someone who already shared their rank.
        leaderboard_opted_in = bool(plan.leaderboard_opt_in) if plan else True
        return render_template('dashboard.html', config=config, user=current_user,
                               course=curriculum(),
                               progress=progress, next_lesson=next_lesson,
                               next_lesson_url=next_lesson_url,
                               url_for=_template_url_for,
                               next_is_foundation=next_is_foundation,
                               next_project=next_project, setup_checks=setup_checks,
                               setup_states=setup_states, setup_done=setup_done,
                               onboarding_complete=onboarding_complete,
                               next_module_id=next_module_id,
                               due_reviews=due_reviews,
                               ml_overview=ml_overview,
                               pathway_comparison=pathway_comparison,
                               pathway_destination=pathway_destination,
                               leaderboard_opted_in=leaderboard_opted_in)
    except Exception:
        current_app.logger.exception('Dashboard error')
        # The template dereferences progress even in the error branch, so the
        # 503 fallback must render with an explicitly empty progress payload
        # rather than omitting it (omitting it raised a second exception).
        return render_template('dashboard.html', course=curriculum(),
                               user=current_user, config={},
                               progress={
                                   'total_lessons': 0, 'completed_lessons': 0,
                                   'total_projects': 0, 'completed_projects': 0,
                                   'course_complete': False, 'modules': [],
                                   'next_lesson_id': None, 'next_action': None,
                               },
                               next_lesson=None, next_lesson_url=None,
                               next_project=None, next_is_foundation=False,
                               onboarding_complete=True, next_module_id=None,
                               due_reviews=0, ml_overview=None,
                               pathway_comparison=None,
                               pathway_destination=None,
                               progress_error=True), 503


@main_bp.route('/lessons')
@login_required
def lessons():
    from app.pathway_scope import (
        course_modules, destination_for, get_user_course_plan, is_ml, pathway_header,
    )
    completions = LessonCompletion.query.filter_by(
        user_id=current_user.id, completed=True
    ).all()
    completed_ids = {item.lesson_id for item in completions}
    plan = get_user_course_plan(current_user.id)
    # The destination decides which modules this page lists at all: an ML
    # learner's catalog is the shared foundation plus their pathway, never the
    # AI continuation, and progress is scoped to match so the totals, the
    # "start here" pointer, and the rows agree.
    destination = destination_for(current_user)
    if is_ml(destination):
        from app.pathway_scope import ml_completion_state
        completed_ids |= ml_completion_state(current_user.id)[0]
    modules = course_modules(destination)
    progress = course_progress(
        current_user, completed=completed_ids, destination=destination
    )
    current_module_id = None
    if progress.get('next_lesson_id'):
        current = _scoped_lesson(destination, progress['next_lesson_id'])
        current_module_id = current.get('module_id') if current else None
    elif progress.get('next_action', {}).get('type') == 'project':
        current_module_id = progress['next_action'].get('module_id')
    # The "second pathway" strip is for learners who are not on the pathway;
    # an ML learner instead gets a card pointing at their own pathway home.
    try:
        ml_overview = None if is_ml(destination) else ml_pathway_overview(current_user.id)
    except Exception:
        current_app.logger.exception('ML pathway overview failed on lessons page')
        ml_overview = None
    return render_template('lessons.html', config=get_effective_config_for_user(current_user),
                           user=current_user, course=curriculum(), modules=modules,
                           completed_ids=completed_ids,
                           completion_sources={
                               item.lesson_id: item.completion_source for item in completions
                           },
                           next_lesson_id=progress['next_lesson_id'],
                           current_module_id=current_module_id,
                           header=pathway_header(destination),
                           ml_overview=ml_overview,
                           pathway_destination=destination,
                           url_for=_template_url_for,
                           skill_level=(plan.skill_level if plan else '') or '')


@main_bp.route('/practice')
@login_required
def practice_catalog():
    from app.practice import all_practice_exercises
    from app.pathway_scope import destination_for, pathway_lessons

    destination = destination_for(current_user)
    lessons_by_id = {
        lesson['id']: lesson for lesson in pathway_lessons(destination)
    }
    exercise_by_id = all_practice_exercises()
    scoped_exercises = [
        exercise for exercise in exercise_by_id.values()
        if exercise['lesson_id'] in lessons_by_id
    ]
    difficulty = request.args.get('difficulty', '').strip().lower()
    skill = request.args.get('skill', '').strip().lower()
    difficulties = sorted({item['difficulty'] for item in scoped_exercises})
    skills = sorted({
        item_skill for item in scoped_exercises
        for item_skill in item['skills']
    })
    if difficulty not in difficulties:
        difficulty = ''
    if skill not in skills:
        skill = ''

    exercises = []
    for exercise in scoped_exercises:
        lesson = lessons_by_id[exercise['lesson_id']]
        if difficulty and exercise['difficulty'] != difficulty:
            continue
        if skill and skill not in exercise['skills']:
            continue
        exercises.append({
            **exercise,
            'lesson_title': lesson['title'],
            'available': lesson_is_available(current_user, lesson['id']),
            'prerequisite_titles': [
                exercise_by_id[item]['title']
                for item in exercise['prerequisites']
                if item in exercise_by_id
            ],
        })
    return render_template(
        'practice.html',
        user=current_user,
        exercises=exercises,
        difficulties=difficulties,
        skills=skills,
        selected_difficulty=difficulty,
        selected_skill=skill,
    )



@main_bp.route('/specializations/machine-learning')
@login_required
def machine_learning_specialization():
    """Show the optional ML pathway without adding it to the shared course."""
    pathway = machine_learning_pathway()
    completions = MLSpecializationLessonCompletion.query.filter_by(
        user_id=current_user.id, pathway_id=PATHWAY_ID
    ).all()
    completed = {item.lesson_id for item in completions}
    projects = {
        item.module_id: item for item in MLSpecializationProject.query.filter_by(
            user_id=current_user.id, pathway_id=PATHWAY_ID
        ).all()
    }
    # ML starts with its own foundation module, so a learner can choose it
    # directly. Shared AI projects remain useful preparation but do not gate it.
    prerequisites_met = True
    ml_project_ids = {
        item.module_id for item in MLSpecializationProject.query.filter_by(
            user_id=current_user.id, pathway_id=PATHWAY_ID, completed=True
        ).all()
    }
    ready_lessons = [
        lesson for lesson in machine_learning_lessons()
        if lesson.get('status') == 'ready'
    ]
    next_lesson_id = None
    if prerequisites_met:
        for lesson in ready_lessons:
            prior_modules = [
                module for module in pathway['modules']
                if module['number'] < lesson['module_number']
                and all(item.get('status') == 'ready' for item in module['lessons'])
            ]
            if any(module['id'] not in ml_project_ids for module in prior_modules):
                break
            if lesson['id'] not in completed:
                next_lesson_id = lesson['id']
                break
    module_progress = ml_module_progress(
        current_user.id, completed=completed, projects=projects
    )
    project_unlocked = {}
    for module in pathway['modules']:
        module_lessons = [lesson['id'] for lesson in module['lessons']]
        prior_modules = [
            item for item in pathway['modules']
            if item['number'] < module['number']
            and all(lesson.get('status') == 'ready' for lesson in item['lessons'])
        ]
        project_unlocked[module['id']] = bool(
            prerequisites_met
            and all(lesson.get('status') == 'ready' for lesson in module['lessons'])
            and set(module_lessons).issubset(completed)
            and all(item['id'] in ml_project_ids for item in prior_modules)
        )
    return render_template(
        'specializations/machine_learning.html',
        pathway=pathway, completed_ids=completed, prerequisites_met=prerequisites_met,
        module_progress=module_progress, project_unlocked=project_unlocked,
        next_lesson_id=next_lesson_id,
        pacing=ml_pathway_pacing(current_user.id),
    )


@main_bp.route('/specializations/machine-learning/lessons/<lesson_id>', methods=['GET', 'POST'])
@login_required
def machine_learning_lesson(lesson_id):
    lesson = get_machine_learning_lesson(lesson_id)
    if not lesson or lesson.get('status') != 'ready':
        abort(404)
    # One gate for the whole pathway: prior module projects and every earlier
    # published lesson in order.
    if not machine_learning_lesson_is_open(current_user.id, lesson_id):
        abort(403)

    completions = MLSpecializationLessonCompletion.query.filter_by(
        user_id=current_user.id, pathway_id=PATHWAY_ID
    ).all()
    completed = {item.lesson_id for item in completions}

    if request.method == 'POST':
        try:
            selected = int(request.form.get('answer', '-1'))
        except (TypeError, ValueError):
            selected = -1
        existing = MLSpecializationLessonCompletion.query.filter_by(
            user_id=current_user.id, pathway_id=PATHWAY_ID, lesson_id=lesson_id
        ).first()
        if selected != lesson['quiz']['answer']:
            # A miss here is the pathway equivalent of a failed course quiz
            # question: it returns through the spaced-review queue.
            record_pathway_review(current_user.id, lesson)
            flash('That answer needs another look. It has been added to your review queue.', 'error')
        else:
            if not existing:
                db.session.add(MLSpecializationLessonCompletion(
                    user_id=current_user.id, pathway_id=PATHWAY_ID, lesson_id=lesson_id,
                ))
            from app.services.skill_passport import update_skill_progress_from_ml_lesson
            update_skill_progress_from_ml_lesson(
                current_user.id, lesson_id, commit=False,
            )
            from app.leaderboard import refresh_leaderboard_score
            refresh_leaderboard_score(current_user.id, commit=False)
            db.session.commit()
            flash('Lesson complete. Your specialization progress has been saved.', 'success')
            return redirect(url_for('main.machine_learning_specialization'))

    existing = lesson_id in completed
    bookmark = LessonBookmark.query.filter_by(
        user_id=current_user.id, lesson_id=lesson_id
    ).first()
    note = LessonNote.query.filter_by(
        user_id=current_user.id, lesson_id=lesson_id
    ).first()
    from app.practice import pathway_exercises_for_lesson
    from app.services.tutor import pathway_context_for_user
    tutor_ctx = pathway_context_for_user(current_user.id, lesson_id=lesson_id)
    tutor_greeting = tutor_ctx.get('tutor_greeting') or (
        "Hi, I’m Ruach-AI, your Machine Learning tutor. I can help you with this lesson, "
        "including the concepts, task, and how to reason through mistakes."
    )
    return render_template(
        'specializations/machine_learning_lesson.html',
        lesson=lesson, completed=existing,
        bookmarked=bookmark is not None,
        lesson_note=note.content if note else '',
        practice_exercises=pathway_exercises_for_lesson(lesson_id),
        tutor_greeting=tutor_greeting,
    )


@main_bp.route('/specializations/shared-foundations/lessons/<lesson_id>', methods=['GET', 'POST'])
@login_required
def shared_foundations_lesson(lesson_id):
    """Shared Foundations lesson page.

    Published (``ready``) lessons render content and accept completion.
    Seeded ``pending`` lessons render an honest "being written" notice and
    accept no completion attempts.
    """
    lesson = get_shared_foundations_lesson(lesson_id)
    if lesson is None:
        abort(404)
    if not foundation_lesson_is_open(current_user.id, lesson_id):
        abort(403)

    ready = lesson.get('status') == 'ready'
    completed_row = LessonCompletion.query.filter_by(
        user_id=current_user.id, lesson_id=lesson_id,
    ).first()
    existing = bool(completed_row and completed_row.completed)
    chain = shared_foundations_lessons()
    lesson_position = next(
        (index + 1 for index, candidate in enumerate(chain)
         if candidate['id'] == lesson_id), 0,
    )
    bookmark = LessonBookmark.query.filter_by(
        user_id=current_user.id, lesson_id=lesson_id,
    ).first()
    note = LessonNote.query.filter_by(
        user_id=current_user.id, lesson_id=lesson_id,
    ).first()

    if ready and request.method == 'POST':
        try:
            selected = int(request.form.get('answer', '-1'))
        except (TypeError, ValueError):
            selected = -1
        if selected != lesson['quiz']['answer']:
            flash('That answer needs another look. Try the lesson sections once more.', 'error')
        else:
            module = foundation_module_of_lesson(lesson_id) or {}
            now = datetime.now(timezone.utc)
            completion = completed_row
            if completion is None:
                completion = LessonCompletion(
                    user_id=current_user.id,
                    lesson_id=lesson_id,
                    subject_id=module.get('id', 'sf'),
                    day_number=int(module.get('number', 0)),
                )
                db.session.add(completion)
            if not completion.completed:
                completion.completed = True
                completion.started_at = completion.started_at or now
                completion.completed_at = now
                completion.completion_source = 'lesson'
                from app.leaderboard import refresh_leaderboard_score
                refresh_leaderboard_score(current_user.id, commit=False)
            # The legacy completion and its foundation mirror must land in one
            # transaction; a failure in either leaves the lesson incomplete.
            mark_foundation_lesson_complete(current_user.id, lesson_id, commit=False)
            db.session.commit()
            flash('Lesson complete. Shared Foundations progress has been saved.', 'success')
            for position, candidate in enumerate(chain):
                if candidate['id'] == lesson_id and position + 1 < len(chain):
                    nxt = chain[position + 1]
                    if foundation_lesson_is_open(current_user.id, nxt['id']):
                        return redirect(url_for('main.shared_foundations_lesson', lesson_id=nxt['id']))
                    break
            return redirect(url_for('main.shared_foundations_lesson', lesson_id=lesson_id))

    next_lesson, next_open = None, False
    for position, candidate in enumerate(chain):
        if candidate['id'] == lesson_id and position + 1 < len(chain):
            next_lesson = chain[position + 1]
            next_open = foundation_lesson_is_open(current_user.id, next_lesson['id'])
            break

    tutor_greeting = (
        "Hi, I’m Ruach-AI, your Shared Foundations tutor. I can help you with this lesson, "
        "including the concepts, task, and how to reason through mistakes."
    )
    try:
        from app.services.tutor import pathway_context_for_user
        tutor_ctx = pathway_context_for_user(current_user.id, lesson_id=lesson_id)
        tutor_greeting = tutor_ctx.get('tutor_greeting') or tutor_greeting
    except Exception:
        pass

    return render_template(
        'specializations/shared_foundations_lesson.html',
        lesson=lesson, completed=existing,
        lesson_position=lesson_position, lesson_total=len(chain),
        bookmarked=bookmark is not None, lesson_note=note.content if note else '',
        next_lesson=next_lesson, next_open=next_open,
        tutor_greeting=tutor_greeting,
    )


@main_bp.route('/quizzes')
@login_required
def quizzes():
    from app.pathway_scope import course_modules, destination_for
    existing = {
        quiz.quiz_id: quiz
        for quiz in Quiz.query.filter(
            Quiz.quiz_id.like('dynamoai_lesson_%')
            | Quiz.quiz_id.like('dynamoai_module_%')
        ).all()
    }
    last_scores = {}
    for result in QuizResult.query.filter_by(user_id=current_user.id).order_by(
        QuizResult.taken_at.desc()
    ).limit(100).all():
        last_scores.setdefault(result.quiz_id, result.score)
    return render_template(
        'quizzes.html', config=get_effective_config_for_user(current_user),
        user=current_user, modules=course_modules(destination_for(current_user)),
        existing_quizzes=existing,
        last_scores=last_scores,
    )


@main_bp.route('/schedule')
@login_required
def schedule():
    from app.pathway_scope import (
        course_modules, destination_for, lesson_by_id,
    )
    destination = destination_for(current_user)
    progress = course_progress(current_user, destination=destination)
    upcoming_events = CalendarEvent.query.filter(
        CalendarEvent.user_id == current_user.id,
        CalendarEvent.start_time >= datetime.now(timezone.utc),
        CalendarEvent.delete_pending.is_(False),
    ).order_by(CalendarEvent.start_time).limit(20).all()
    from app.google_calendar import resolve_timezone, stored_utc
    scheduled_events = [{
        'event': event,
        'start_local': stored_utc(event.start_time).astimezone(resolve_timezone(event.time_zone)),
        'end_local': stored_utc(event.end_time).astimezone(resolve_timezone(event.time_zone)),
    } for event in upcoming_events]
    # Resolved through the scoped catalog so an ML learner's next step can be a
    # pathway lesson, which has no ordinal in the AI curriculum.
    next_lesson = lesson_by_id(destination, progress['next_lesson_id'])
    return render_template('schedule.html', config=get_effective_config_for_user(current_user),
                           user=current_user, modules=course_modules(destination),
                           progress=progress,
                           upcoming_events=upcoming_events, scheduled_events=scheduled_events,
                           next_action=progress['next_action'],
                           next_lesson=next_lesson)


@main_bp.route('/progress')
@login_required
def progress():
    from datetime import datetime, timedelta, timezone
    from app.pathway_scope import (
        destination_for, is_ml, pathway_lessons, pathway_pace,
    )
    config = get_effective_config_for_user(current_user)
    completions = LessonCompletion.query.filter_by(
        user_id=current_user.id, completed=True
    ).all()
    dates = {item.completed_at.date() for item in completions if item.completed_at}
    streak = 0
    cursor = learner_today()
    if cursor not in dates:
        cursor -= timedelta(days=1)
    while cursor in dates:
        streak += 1
        cursor -= timedelta(days=1)
    if not config.get('progress', {}).get('track_streaks', True):
        streak = 0
    quizzes = QuizResult.query.filter_by(user_id=current_user.id).order_by(
        QuizResult.taken_at.desc()
    ).limit(10).all()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=30)
    track_time = config.get('progress', {}).get('track_time_spent', True)
    minutes = 0
    if track_time:
        minutes = db.session.query(db.func.coalesce(db.func.sum(StudySession.duration_minutes), 0)).filter(
            StudySession.user_id == current_user.id, StudySession.date >= cutoff.date()
        ).scalar() or 0
    due_reviews = ReviewItem.query.filter_by(user_id=current_user.id, active=True).filter(
        ReviewItem.due_at <= now
    ).count()
    heatmap = None
    try:
        from collections import Counter
        from app.models import MLSpecializationLessonCompletion
        day_counts = Counter(
            item.completed_at.date() for item in completions if item.completed_at
        )
        for row in MLSpecializationLessonCompletion.query.filter_by(
            user_id=current_user.id, pathway_id=PATHWAY_ID
        ).all():
            if row.completed_at:
                day_counts[row.completed_at.date()] += 1
        today = learner_today()
        start = today - timedelta(days=today.weekday()) - timedelta(weeks=25)
        weeks = []
        for w in range(26):
            column = []
            for d in range(7):
                day = start + timedelta(days=w * 7 + d)
                if day > today:
                    column.append(None)
                else:
                    count = day_counts.get(day, 0)
                    level = 0 if count == 0 else (1 if count == 1 else (2 if count <= 3 else (3 if count <= 5 else 4)))
                    column.append({'date': day, 'count': count, 'level': level})
            weeks.append(column)
        total = sum(day_counts.get(start + timedelta(days=w * 7 + d), 0) for w in range(26) for d in range(7))
        active_days = sum(1 for column in weeks for cell in column if cell and cell['count'] > 0)
        month_marks = []
        previous_month = None
        for index, column in enumerate(weeks):
            first = next((cell for cell in column if cell), None)
            if first:
                month = first['date'].strftime('%b')
                if month != previous_month:
                    month_marks.append({'index': index, 'label': month})
                    previous_month = month
        heatmap = {'weeks': weeks, 'total': total, 'active_days': active_days, 'months': month_marks}
    except Exception:
        current_app.logger.exception('Could not build activity heatmap')
    analytics = {
        'streak': streak, 'minutes_30d': minutes, 'due_reviews': due_reviews,
        'quiz_results': quizzes,
    }
    recent_completions = sorted(
        completions, key=lambda item: item.completed_at or datetime.now(timezone.utc), reverse=True
    )[:8]
    completed = {item.lesson_id for item in completions}
    projects = CourseProject.query.filter_by(
        user_id=current_user.id, completed=True
    ).all()
    completed_project_ids = {item.module_id for item in projects}
    # The destination decides what this page counts: an ML learner's course is
    # the shared foundation plus their pathway, so the denominators, the module
    # grid, and the lesson titles beside recent activity all come from the
    # scoped catalog rather than the full AI course.
    destination = destination_for(current_user)
    if is_ml(destination):
        from app.pathway_scope import ml_completion_state
        ml_lessons, ml_projects = ml_completion_state(current_user.id)
        completed |= ml_lessons
        completed_project_ids |= ml_projects
    progress_data = course_progress(
        current_user, completed=completed,
        completed_projects=completed_project_ids, destination=destination
    )
    track = user_track(current_user)
    from app.leaderboard import leaderboard_data
    leaderboard_info = leaderboard_data(current_user)
    lesson_map = {
        lesson['id']: lesson for lesson in pathway_lessons(destination)
    }
    # A confirmed ML destination replaces the AI course's 12/10/5-month plan:
    # its course spans two manifests, so pace is derived from weekly hours over
    # the whole pathway instead of monthly milestones over modules 00-12.
    pace = pathway_pace(current_user.id, destination)
    milestones = (
        [] if pace else monthly_milestone_progress(
            progress_data, completed_project_ids, track
        )
    )
    return render_template('progress.html', config=config,
                           user=current_user, progress=progress_data,
                           analytics=analytics,
                           milestones=milestones,
                           pace=pace,
                           tracks=TRACKS, selected_track=track,
                           track_label=track_label(track),
                           leaderboard=leaderboard_info,
                           leaderboard_opted_in=leaderboard_info['opted_in'],
                           recent_completions=recent_completions,
                           recent_lessons={
                               item.lesson_id: lesson_map.get(item.lesson_id)
                               for item in recent_completions
                           },
                           pathway_destination=destination,
                           completed_project_ids=completed_project_ids,
                           heatmap=heatmap)


@main_bp.route('/review')
@login_required
def review():
    return render_template('review.html', user=current_user)


@main_bp.route('/settings')
@login_required
def settings():
    return render_template('settings.html', config=get_effective_config_for_user(current_user),
                           user=current_user,
                           gemini_configured=bool(current_app.config.get('GEMINI_API_KEY')))


@main_bp.route('/support', methods=['GET', 'POST'])
@login_required
def support():
    """Let learners privately report a bug or suggest an improvement."""
    if request.method == 'POST':
        category = (request.form.get('category') or '').strip()
        subject = (request.form.get('subject') or '').strip()
        message = (request.form.get('message') or '').strip()
        allowed_categories = {'bug', 'feature', 'content', 'other'}
        if category not in allowed_categories:
            flash('Choose a valid request type.', 'error')
        elif not 4 <= len(subject) <= 160:
            flash('Add a short subject (4–160 characters).', 'error')
        elif not 20 <= len(message) <= 5000:
            flash('Describe the issue or idea in 20–5,000 characters.', 'error')
        else:
            from app.rate_limit import enforce_rate_limit
            enforce_rate_limit('support-request-user', str(current_user.id))
            referrer = urlsplit(request.referrer or '')
            request_host = urlsplit(request.host_url).netloc
            page_path = (
                referrer.path[:500]
                if referrer.netloc == request_host and referrer.path.startswith('/')
                else None
            )
            report = SupportRequest(
                user_id=current_user.id,
                category=category,
                subject=subject,
                message=message,
                page_url=page_path,
            )
            db.session.add(report)
            db.session.commit()
            flash('Thanks for helping improve RUACH. Your request was sent to the support team.', 'success')
            return redirect(url_for('main.support'))
    reports = SupportRequest.query.filter_by(user_id=current_user.id).order_by(
        SupportRequest.created_at.desc()
    ).limit(10).all()
    return render_template('support.html', user=current_user, reports=reports)


@main_bp.route('/lesson/<lesson_id>')
@login_required
def lesson_detail(lesson_id):
    from app.pathway_scope import (
        destination_for, is_ml, pathway_lessons,
    )
    # The generic lesson URL is still emitted by dashboard/progress pointers
    # for shared-foundation and ML lessons. Resolve it against the learner's
    # scoped catalogue instead of the AI-only bundled curriculum.
    destination = destination_for(current_user)
    lesson = _scoped_lesson(destination, lesson_id)
    if not lesson:
        abort(404)
    from app.learning import completed_lesson_ids, completed_project_modules
    from app.practice import practice_exercises_for_lesson
    from app.models import VideoProgress
    completed = completed_lesson_ids(current_user)
    completed_projects = completed_project_modules(current_user)
    if not lesson_is_available(
        current_user, lesson_id, completed=completed, completed_projects=completed_projects
    ):
        abort(403)
    if is_ml(destination):
        from app.pathway_scope import ml_completion_state
        ml_lessons, ml_projects = ml_completion_state(current_user.id)
        completed |= ml_lessons
        completed_projects |= ml_projects
    video_progress = None
    if lesson.get('video'):
        video_progress = VideoProgress.query.filter_by(
            user_id=current_user.id, lesson_id=lesson_id
        ).first()
        if video_progress and video_progress.video_id != lesson['video']['id']:
            video_progress = None
    # Prev/next walk the scoped catalog, so the learner after the last
    # foundation lesson is offered the pathway's first lesson rather than a
    # module 03 lesson they cannot open.
    scoped = pathway_lessons(destination)
    position = next(
        (index for index, item in enumerate(scoped) if item['id'] == lesson_id),
        None,
    )
    previous_lesson = (
        scoped[position - 1] if position and position > 0 else None
    )
    next_lesson = (
        scoped[position + 1]
        if position is not None and position + 1 < len(scoped) else None
    )
    progress = course_progress(
        current_user, completed=completed, completed_projects=completed_projects,
        destination=destination
    )
    try:
        bookmarked = LessonBookmark.query.filter_by(
            user_id=current_user.id, lesson_id=lesson_id
        ).first() is not None
        note = LessonNote.query.filter_by(
            user_id=current_user.id, lesson_id=lesson_id
        ).first()
    except SQLAlchemyError:
        # Older deployments may not have applied the notes/bookmarks migration.
        # Keep course content readable while logging the schema issue.
        db.session.rollback()
        current_app.logger.exception(
            'Lesson notes/bookmarks unavailable for user %s, lesson %s',
            current_user.id, lesson_id,
        )
        bookmarked, note = False, None
        flash('Lesson loaded, but saved notes and bookmarks are unavailable until the database update is applied.', 'info')
    try:
        from app.services.tutor import pathway_context_for_user
        tutor_ctx = pathway_context_for_user(current_user.id, lesson_id=lesson_id)
    except Exception:
        tutor_ctx = {}
    tutor_greeting = tutor_ctx.get('tutor_greeting') or (
        'Hi, I’m Ruach-AI, your tutor for the RUACH AI & ML Engineering course. '
        'What would you like to understand better in this lesson?'
    )
    return render_template('lessons/detail.html', lesson=lesson, module=lesson['_module'],
                           completed=completed,
                           setup_checks=SETUP_CHECKS,
                           setup_states=stored_setup_checks(current_user),
                           practice_exercises=practice_exercises_for_lesson(lesson_id),
                           next_lesson_id=progress['next_lesson_id'],
                           next_action=progress['next_action'],
                           projects_url=url_for('projects.project_page'),
                           video_progress=video_progress,
                           previous_lesson=previous_lesson,
                           next_lesson=next_lesson,
                           tutor_greeting=tutor_greeting,
                           tutor_pathway_context=tutor_ctx,
                           next_lesson_available=(
                               next_lesson is not None
                               and (
                                   next_lesson['id'] in completed
                                   or next_lesson['id'] == progress['next_lesson_id']
                               )
                           ),
                           total_lessons=len(scoped),
                           bookmarked=bookmarked,
                           lesson_note=note.content if note else '',
                           config=get_effective_config_for_user(current_user), user=current_user)


@main_bp.route('/api/settings/preferences', methods=['POST'])
@login_required
def update_preferences():
    data = get_json_object()
    if not isinstance(data, dict) or set(data) - {'ai', 'progress', 'google_calendar'}:
        return jsonify({'error': 'Only AI model, progress, and calendar preferences are editable'}), 400
    allowed = {'ai': {'model_tier'}, 'progress': {'track_streaks', 'track_time_spent'},
               'google_calendar': {'enabled', 'calendar_id', 'event_prefix', 'reminder_minutes'}}
    for section, values in data.items():
        if not isinstance(values, dict) or set(values) - allowed[section]:
            return jsonify({'error': f'Invalid {section} preferences'}), 400
    if 'ai' in data and data['ai'].get('model_tier') not in {'flash', 'pro'}:
        return jsonify({'error': 'model_tier must be flash or pro'}), 400
    if 'progress' in data and any(
        not isinstance(value, bool)
        for value in data['progress'].values()
    ):
        return jsonify({'error': 'Progress preferences must be boolean'}), 400
    if 'google_calendar' in data:
        calendar = data['google_calendar']
        for field in ('calendar_id', 'event_prefix'):
            if field in calendar and (
                not isinstance(calendar[field], str)
                or not calendar[field].strip()
                or len(calendar[field]) > 200
                or any(character in calendar[field] for character in '\r\n')
            ):
                return jsonify({'error': f'{field} must be a non-empty single-line string of at most 200 characters'}), 400
            if isinstance(calendar.get(field), str):
                calendar[field] = calendar[field].strip()
        if 'enabled' in calendar and not isinstance(calendar['enabled'], bool):
            return jsonify({'error': 'enabled must be true or false'}), 400
        if 'reminder_minutes' in calendar:
            reminders = calendar['reminder_minutes']
            # Consumers (app.google_calendar) expect a list of minute offsets;
            # Google allows at most five overrides per event.
            if (not isinstance(reminders, list) or len(reminders) > 5
                    or any(not isinstance(value, int) or isinstance(value, bool)
                           or not 0 <= value <= 40320 for value in reminders)):
                return jsonify({
                    'error': 'reminder_minutes must be a list of at most five '
                             'integers between 0 and 40320'
                }), 400
        previous_config = get_effective_config_for_user(current_user)
        if (
            'calendar_id' in calendar
            and calendar['calendar_id'] != previous_config['google_calendar']['calendar_id']
            and CalendarEvent.query.filter_by(
                user_id=current_user.id, synced_to_google=True
            ).count()
        ):
            return jsonify({'error': 'Remove existing app-managed Google Calendar events before changing the calendar ID'}), 409
    prefs = get_user_preferences(current_user)
    for section, values in data.items():
        prefs.setdefault(section, {}).update(values)
    set_user_preferences(current_user, prefs)
    db.session.commit()
    if (
        'google_calendar' in data
        and CalendarEvent.query.filter_by(user_id=current_user.id).count()
    ):
        try:
            from app.routes.calendar import reconcile_calendar_schedule
            reconcile_calendar_schedule(
                current_user,
                get_effective_config_for_user(current_user)['schedule']['daily_blocks'],
            )
        except GoogleAuthorizationError:
            return jsonify({'error': 'Preferences saved, but Google Calendar needs to be reconnected.'}), 401
        except GoogleCalendarError as error:
            current_app.logger.warning(
                'Calendar preference reconciliation failed for user %s: %s',
                current_user.id, error,
            )
            return jsonify({
                'error': f'Preferences saved, but {error}',
            }), 502
        except Exception:
            current_app.logger.exception('Could not reconcile Calendar preferences for user %s', current_user.id)
            return jsonify({'error': 'Preferences saved, but Calendar sync is incomplete. Retry to finish syncing.'}), 502
    return jsonify({'status': 'success'})


@main_bp.route('/notifications')
@login_required
def notifications_page():
    """Full list of the derived shell notifications."""
    from app.services.notifications import build_notifications

    items = build_notifications(current_user)
    return render_template('notifications.html', items=items)


@main_bp.route('/foundations')
@login_required
def foundations():
    """The shared foundations — the common start of every pathway."""
    from app.pathway_scope import (
        destination_for, foundation_completion_state, pathway_modules,
    )

    destination = destination_for(current_user)
    modules = pathway_modules('shared-foundations', user_id=current_user.id)
    from app.foundations_pathway import foundation_open_lesson_ids
    completed = foundation_completed_lesson_ids(current_user.id)
    open_ids = foundation_open_lesson_ids(current_user.id)
    for module in modules:
        next_lesson = next(
            (
                lesson for lesson in module['lessons']
                if lesson['id'] in open_ids and lesson['id'] not in completed
            ),
            None,
        )
        module['_canonical_next'] = next_lesson
        module['_next_lesson_id'] = next_lesson['id'] if next_lesson else None
        module['_canonical_total'] = len(module['lessons'])
        module['_canonical_completed'] = sum(
            1 for lesson in module['lessons'] if lesson['id'] in completed
        )
        module['_missing_lessons'] = [
            {'id': lesson['id'], 'title': lesson.get('title') or lesson['id']}
            for lesson in module['lessons']
            if lesson['id'] not in completed
        ]
        module['_project_ready'] = False
        module['_project_completed'] = False
    state = foundation_completion_state(current_user.id)
    return render_template(
        'foundations.html', modules=modules, foundation=state,
        pathway_destination=destination,
    )


@main_bp.route('/achievements')
@login_required
def achievements():
    """Badge wall computed from the learner's existing records."""
    from app.services.achievements import compute_achievements

    badges = compute_achievements(current_user)
    earned = sum(1 for badge in badges if badge['earned'])
    return render_template(
        'achievements.html', badges=badges, earned=earned, total=len(badges),
    )


@main_bp.route('/gates')
@login_required
def gates():
    """A gate-by-gate view of the learner's course progression."""
    from app.pathway_scope import destination_for

    completed_ids = completed_lesson_ids(current_user)
    completed_project_ids = completed_project_modules(current_user)
    progress = course_progress(
        current_user, completed=completed_ids,
        completed_projects=completed_project_ids,
    )
    plan = CoursePlan.query.filter_by(user_id=current_user.id).first()
    # Active logic reads from LearnerPathwayEnrollment; fallback to deprecated
    # CoursePlan.pathway_destination column for rollback compatibility.
    pathway_destination = destination_for(current_user.id)
    if pathway_destination is None and plan is not None:
        from app.pathway_scope import normalize_pathway_id
        pathway_destination = (
            normalize_pathway_id(plan.pathway_destination)
            or 'shared-foundations'
        )
    next_action = progress.get('next_action') or {}
    next_module_id = None
    if next_action.get('type') == 'project':
        next_module_id = next_action.get('module_id')
    elif next_action.get('lesson_id'):
        focused = get_lesson(next_action['lesson_id']) or get_machine_learning_lesson(
            next_action['lesson_id']
        )
        next_module_id = focused.get('module_id') if focused else None
    # ML destination intentionally carries no next_action (the ML card owns it);
    # without it the map would mark the learner's live module as locked, so
    # fall back to the first incomplete gate.
    if next_module_id is None:
        for module in progress['modules']:
            if (
                module['completed_lessons'] < module['total_lessons']
                or not module['project_completed']
            ):
                next_module_id = module['id']
                break
    tracks = []
    for module in progress['modules']:
        lessons_done = module['completed_lessons']
        total_lessons = module['total_lessons']
        project_done = module['project_completed']
        if project_done and lessons_done == total_lessons:
            state = 'complete'
        elif module['id'] == next_module_id:
            state = 'project' if lessons_done == total_lessons else 'current'
        elif lessons_done == total_lessons and not project_done:
            # Earlier module whose lessons are finished but project pending,
            # and it is not the actionable gate — treat as current too.
            state = 'project'
        else:
            state = 'locked'
        tracks.append({
            **module,
            'state': state,
            'lessons_left': max(total_lessons - lessons_done, 0),
        })
    total = len(tracks)
    cleared = sum(1 for item in tracks if item['state'] == 'complete')
    return render_template(
        'gates.html',
        tracks=tracks,
        cleared=cleared,
        total=total,
        completed_lessons=progress['completed_lessons'],
        total_lessons=progress['total_lessons'],
        pathway_destination=pathway_destination,
    )


# ---------------------------------------------------------------------------
# Engineering Labs 2.0 (M7) — catalog, scenarios, reset/completion evidence
# ---------------------------------------------------------------------------

_LABS_CACHE = None


def _engineering_labs_data():
    global _LABS_CACHE
    if _LABS_CACHE is None:
        path = current_app.root_path + '/data/engineering_labs.json'
        with open(path, encoding='utf-8') as handle:
            _LABS_CACHE = json.load(handle)
    return _LABS_CACHE


def _find_lab(domain_id, lab_id):
    data = _engineering_labs_data()
    domain = next((item for item in data.get('domains', []) if item.get('id') == domain_id), None)
    if domain is None:
        return None, None
    lab = next((item for item in domain.get('labs', []) if item.get('id') == lab_id), None)
    if lab is None:
        return domain, None
    return domain, lab


@main_bp.route('/labs')
@login_required
def engineering_labs():
    data = _engineering_labs_data()
    domains = data.get('domains', [])
    domain = request.args.get('domain')
    selected = None
    if domain:
        selected = next((item for item in domains if item.get('id') == domain), None)
    # Load completion status for current user (best-effort).
    completions = {}
    try:
        from app.models import EngineeringLabCompletion
        rows = EngineeringLabCompletion.query.filter_by(user_id=current_user.id).all()
        completions = {(r.domain_id, r.lab_id): r for r in rows}
    except Exception:
        current_app.logger.exception('Failed to load engineering lab completions')
    return render_template(
        'labs/index.html',
        domains=domains,
        selected_domain=selected,
        completions=completions,
    )


@main_bp.route('/labs/<domain_id>/<lab_id>')
@login_required
def engineering_lab_detail(domain_id, lab_id):
    domain, lab = _find_lab(domain_id, lab_id)
    if domain is None or lab is None:
        abort(404)
    completion = None
    try:
        from app.models import EngineeringLabCompletion
        completion = EngineeringLabCompletion.query.filter_by(
            user_id=current_user.id, domain_id=domain_id, lab_id=lab_id
        ).first()
    except Exception:
        current_app.logger.exception('Failed to load engineering lab completion')
    return render_template(
        'labs/detail.html',
        domain=domain,
        lab=lab,
        completion=completion,
    )


@main_bp.route('/labs/<domain_id>/<lab_id>/complete', methods=['POST'])
@login_required
def engineering_lab_complete(domain_id, lab_id):
    domain, lab = _find_lab(domain_id, lab_id)
    if domain is None or lab is None:
        abort(404)
    data = get_json_object() or {}
    notes = data.get('evidence_notes', '')
    if not isinstance(notes, str):
        notes = ''
    notes = notes.strip()[:5000]
    try:
        from app.models import EngineeringLabCompletion
        record = EngineeringLabCompletion.query.filter_by(
            user_id=current_user.id, domain_id=domain_id, lab_id=lab_id
        ).first()
        now = datetime.now(timezone.utc)
        if record is None:
            record = EngineeringLabCompletion(
                user_id=current_user.id, domain_id=domain_id, lab_id=lab_id,
            )
            db.session.add(record)
        record.status = 'completed'
        record.evidence_notes = notes or record.evidence_notes
        record.completed_at = now
        record.updated_at = now
        db.session.commit()
        return jsonify({
            'status': 'completed',
            'domain_id': domain_id,
            'lab_id': lab_id,
            'completed_at': now.isoformat(),
            'evidence_notes': record.evidence_notes or '',
        })
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Failed to save engineering lab completion')
        return jsonify({'error': 'Could not save lab completion evidence'}), 500


@main_bp.route('/labs/<domain_id>/<lab_id>/reset', methods=['POST'])
@login_required
def engineering_lab_reset(domain_id, lab_id):
    domain, lab = _find_lab(domain_id, lab_id)
    if domain is None or lab is None:
        abort(404)
    try:
        from app.models import EngineeringLabCompletion
        record = EngineeringLabCompletion.query.filter_by(
            user_id=current_user.id, domain_id=domain_id, lab_id=lab_id
        ).first()
        now = datetime.now(timezone.utc)
        if record is None:
            record = EngineeringLabCompletion(
                user_id=current_user.id, domain_id=domain_id, lab_id=lab_id,
            )
            db.session.add(record)
        record.status = 'reset'
        record.reset_at = now
        record.updated_at = now
        db.session.commit()
        return jsonify({
            'status': 'reset',
            'domain_id': domain_id,
            'lab_id': lab_id,
            'reset_at': now.isoformat(),
        })
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Failed to reset engineering lab')
        return jsonify({'error': 'Could not reset lab state'}), 500
