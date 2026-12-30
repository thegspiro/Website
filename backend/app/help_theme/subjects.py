"""Where each guide, wiki page and problem goes in /help (see library.py).

Every page The Logbook publishes is sorted into a subject here, and a subject
sits under one menu: "Use the app" or "Run your server". A page is named by
its path in the repository. "*" matches any part of one, so a new page with a
usual name, such as wiki/Integration-Something.md, finds its subject without a
change here. A page nothing matches is listed under "Other reference" on the
Developers page, and a page that is no longer there is ignored.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.help_theme.task_titles import GUIDES

USE, SERVER = "use", "server"


@dataclass(frozen=True)
class Subject:
    slug: str
    name: str
    icon: str
    menu: str
    about: str
    # Pages that explain it, that help set it up, and that are for developers.
    learn: tuple[str, ...] = ()
    setup: tuple[str, ...] = ()
    developers: tuple[str, ...] = ()
    # Parts of another subject's guide that belong here too: "<guide>#<heading>".
    parts: tuple[str, ...] = ()
    officers: bool = False
    # Its name under "Fix a problem", where that reads better.
    fix_name: str = ""

    @property
    def path(self) -> str:
        """Its page under docs-site/content/."""
        folder = "tasks" if self.menu == USE else "server"
        return f"{folder}/{self.slug}/index.md"


def _guide(stem: str, about: str, **more) -> Subject:
    """A subject that has a training guide keeps the guide's own name."""
    slug, name, icon = GUIDES[stem]
    return Subject(slug, name, icon, USE, about, **more)


SUBJECTS = (
    _guide(
        "00-getting-started",
        "Signing in for the first time and finding your way around.",
        learn=("docs/training/GLOSSARY.md", "docs/training/README.md"),
        fix_name="Signing in and passwords",
    ),
    _guide(
        "10-mobile-pwa",
        "Putting The Logbook on your phone, notifications and scanning.",
    ),
    _guide(
        "03-scheduling",
        "Working shifts, running them and setting them up.",
        learn=("wiki/Module-Scheduling.md",),
        setup=("docs/PLATOON_SETUP.md", "wiki/Scheduling-History-Import.md"),
        developers=("wiki/Module-Scheduling-Developer.md",),
    ),
    _guide(
        "04-events-meetings",
        "Events, meetings, minutes and public outreach.",
        learn=(
            "wiki/Module-Events.md",
            "wiki/Module-Meeting-Minutes.md",
            "wiki/Public-Programs.md",
        ),
        developers=("wiki/Module-Events-Developer.md", "docs/MEETING_MINUTES_MODULE.md"),
    ),
    _guide(
        "02-training",
        "Classes, records, programs and evaluations.",
        learn=(
            "wiki/Module-Training.md",
            "wiki/Module-Evaluations.md",
            "wiki/Training-Compliance-Calculations.md",
        ),
        developers=(
            "wiki/Module-Training-Developer.md",
            "docs/TRAINING_PROGRAMS.md",
            "docs/EVALUATIONS_MODULE.md",
            "docs/training-compliance-calculations.md",
        ),
    ),
    _guide(
        "09-skills-testing",
        "Skill sheets, tests and practice.",
        learn=("wiki/Module-Skills-Testing.md",),
        developers=("docs/SKILLS_TESTING_FEATURE.md",),
    ),
    _guide("02-knowledge-tests", "Writing written tests and taking them."),
    _guide(
        "02-knowledge-test-cheating",
        "Giving a written test under supervision.",
        officers=True,
    ),
    _guide(
        "05-inventory",
        "Gear, sizes, labels, tags and medical supplies.",
        learn=(
            "wiki/Module-Inventory.md",
            "wiki/Module-Medical-Supplies.md",
            "wiki/Module-Label-Printing.md",
        ),
        setup=("wiki/Inventory-NFC-Tags.md",),
        developers=(
            "wiki/Module-Inventory-Developer.md",
            "docs/INVENTORY_MODULE.md",
            "docs/MEDICAL_SUPPLIES_MODULE.md",
            "docs/LABEL_PRINTING_MODULE.md",
        ),
    ),
    _guide(
        "06-apparatus-facilities",
        "Vehicles, maintenance, stations and rooms.",
        learn=("wiki/Module-Apparatus.md",),
        developers=("docs/APPARATUS_MODULE.md",),
    ),
    _guide(
        "07-documents-forms",
        "Files, forms, notices and department messages.",
        learn=("wiki/Module-Communications.md",),
        developers=("docs/FORMS_MODULE.md", "docs/COMMUNICATIONS_MODULE.md"),
    ),
    _guide(
        "13-medical-screening",
        "Physicals and screening requirements.",
        learn=("wiki/Module-Medical-Screening.md",),
        developers=("docs/MEDICAL_SCREENING_MODULE.md",),
    ),
    _guide(
        "14-elections",
        "Nominations, ballots, votes and results.",
        learn=("wiki/Module-Elections.md",),
        developers=("wiki/Module-Elections-Developer.md",),
    ),
    _guide(
        "18-storefront",
        "Ordering department apparel, and running the store.",
        setup=("docs/STOREFRONT_PAYPAL.md",),
        developers=("docs/STOREFRONT_MODULE.md",),
    ),
    _guide(
        "17-privacy-data-rights",
        "Your data, and how records requests are answered.",
        learn=("wiki/Security-Privacy.md",),
    ),
    _guide(
        "01-membership",
        "The roster, statuses, leave, ID cards and leaving.",
        learn=("docs/DROP_NOTIFICATIONS.md",),
        setup=("wiki/Member-ID-Cards.md",),
        officers=True,
    ),
    _guide(
        "15-prospective-members",
        "From a first application to a new member.",
        learn=("wiki/Module-Prospective-Members.md",),
        developers=("docs/PROSPECTIVE_MEMBERS_MODULE.md",),
        officers=True,
    ),
    Subject(
        "admin-hours",
        "Admin hours and the hours board",
        "material-clock-check",
        USE,
        "Time spent on station work, and the board that shows it.",
        learn=("wiki/Module-Admin-Hours.md", "wiki/Module-Hours-Board.md"),
        parts=("08-admin-reports#admin-hours", "01-membership#hours-board"),
        officers=True,
    ),
    Subject(
        "compliance",
        "Compliance",
        "material-shield-check",
        USE,
        "Who meets the department's requirements, and how that is worked out.",
        learn=("wiki/Compliance-Hub.md", "wiki/Module-Compliance.md"),
        setup=("wiki/Compliance-Configuration.md",),
        developers=("docs/COMPLIANCE.md", "docs/COMPLIANCE_CONFIG.md"),
        parts=("08-admin-reports#compliance-settings",),
        officers=True,
    ),
    _guide(
        "11-finance",
        "Budgets, purchases, reimbursements and dues.",
        learn=("wiki/Module-Finance.md",),
        developers=("docs/FINANCE_MODULE.md",),
        officers=True,
    ),
    _guide(
        "12-grants-fundraising",
        "Grants, donors and campaigns.",
        learn=("wiki/Module-Grants-Fundraising.md",),
        developers=("docs/GRANTS_FUNDRAISING_MODULE.md",),
        officers=True,
    ),
    _guide(
        "08-admin-reports",
        "Positions, reports, email wording and the audit log.",
        learn=("wiki/Administration-Pages.md", "wiki/Module-Testing-Checklist.md"),
        developers=("docs/PDF_REPORTS.md",),
        officers=True,
    ),
    Subject(
        "governance",
        "Governance and the org chart",
        "material-sitemap",
        USE,
        "Bylaws and policies, officers and who reports to whom.",
        learn=(
            "wiki/Module-Governance-Legal.md",
            "wiki/Module-Governance-Org-Chart.md",
            "docs/DEPARTMENT_OFFICERS.md",
        ),
        parts=(
            "08-admin-reports#governance-legal-documents",
            "08-admin-reports#governance-organizational-chart",
        ),
        officers=True,
    ),
    Subject(
        "website",
        "Public website and short links",
        "material-web",
        USE,
        "The department's public pages, its forms and its short links.",
        learn=("wiki/Public-Website.md", "wiki/Module-Short-Links.md"),
        developers=(
            "docs/PUBLIC_WEBSITE.md",
            "docs/PUBLIC_PORTAL_MODULE.md",
            "docs/SHORT_LINKS_MODULE.md",
        ),
        parts=(
            "08-admin-reports#public-portal-configuration",
            "08-admin-reports#short-links",
        ),
        officers=True,
    ),
    Subject(
        "history",
        "Department history",
        "material-history",
        USE,
        "Past members, old stations and the articles about them.",
        learn=("wiki/Module-History.md",),
        developers=("docs/HISTORY_MODULE.md",),
        parts=("01-membership#history",),
        officers=True,
    ),
    _guide(
        "16-integrations",
        "Connecting calendars, chat, payments and other services.",
        setup=("wiki/Integration-*.md",),
        developers=("docs/ZEFFY_INTEGRATION.md",),
        officers=True,
    ),
    Subject(
        "install",
        "Install it",
        "material-server",
        SERVER,
        "On Unraid, a NAS, Docker, Proxmox or a cloud provider.",
        learn=(
            "wiki/Installation.md",
            "wiki/Deployment-*.md",
            "docs/deployment/*.md",
            "docs/DEPLOYMENT.md",
            "docs/PORT_CONFIGURATION.md",
            "docs/DEPARTMENT_INSTALLS.md",
        ),
        fix_name="Installing and starting the server",
    ),
    Subject(
        "first-setup",
        "First-time setup",
        "material-flag-checkered",
        SERVER,
        "The setup wizard, step by step.",
        learn=("wiki/Onboarding.md", "docs/ONBOARDING_FLOW.md"),
    ),
    Subject(
        "settings",
        "Settings, modules and roles",
        "material-tune",
        SERVER,
        "Environment settings, what is switched on and who may do what.",
        learn=(
            "wiki/Configuration-Environment.md",
            "wiki/Configuration-Modules.md",
            "wiki/Role-System.md",
            "wiki/Configuration-*.md",
        ),
    ),
    Subject(
        "email",
        "Email",
        "material-email",
        SERVER,
        "Getting email out of the server and into inboxes.",
        learn=("docs/EMAIL_DELIVERABILITY.md",),
        parts=("08-admin-reports#email-settings", "08-admin-reports#email-templates"),
        fix_name="Email that is not sent or looks wrong",
    ),
    Subject(
        "upgrades",
        "Upgrades",
        "material-update",
        SERVER,
        "Moving to a new version, and what each one changes.",
        learn=("docs/UPGRADING.md", "docs/release-notes/*.md"),
    ),
    Subject(
        "backups",
        "Backups and recovery",
        "material-backup-restore",
        SERVER,
        "Copies of your data, and getting it back.",
        learn=("wiki/Backup-Recovery.md", "docs/BACKUP.md"),
    ),
    Subject(
        "security",
        "Security",
        "material-lock",
        SERVER,
        "Sign-in rules, encryption, HIPAA and policies to adopt.",
        learn=(
            "wiki/Security-Overview.md",
            "wiki/Configuration-Security.md",
            "wiki/Security-*.md",
            "docs/MFA.md",
            "docs/KEY_ROTATION.md",
            "docs/TLS.md",
            "docs/POST_QUANTUM_TLS.md",
            "docs/FILE_STORAGE_HARDENING.md",
            "docs/ISO_STANDARDS_ASSESSMENT.md",
            "docs/policies/README.md",
            "docs/policies/*.md",
        ),
        developers=("docs/AES256_GCM_BACKFILL_RUNBOOK.md", "docs/security/*.md"),
        fix_name="Security rules and the audit log",
    ),
    Subject(
        "running",
        "Look after the server",
        "material-heart-pulse",
        SERVER,
        "Commands for checking on it, its logs and its database.",
        learn=("wiki/Quick-Reference.md",),
        fix_name="Containers, the database and slow pages",
    ),
)

# The Developers page, under its own headings.
DEVELOPERS = (
    (
        "Work on the code",
        (
            "wiki/Contributing.md",
            "wiki/Technology-Stack.md",
            "wiki/Development-*.md",
            "docs/TYPESCRIPT_SAFEGUARDS.md",
            "docs/ENUM_CONVENTIONS.md",
        ),
    ),
    (
        "Interfaces and data",
        (
            "wiki/API-Reference.md",
            "docs/PUBLIC_API_DOCUMENTATION.md",
            "wiki/Database-Schema.md",
            "docs/DATABASE_SCHEMA.md",
            "docs/ALEMBIC_MIGRATIONS.md",
            "docs/CALCULATIONS.md",
        ),
    ),
    ("Releases", ("docs/RELEASING.md", "docs/DOCKER-BUILD-PUBLISH.md")),
)
OTHER = "Other reference"

# The project's own records and lists. They keep their addresses, so links to
# them work, and are left out of the menus and the search. The Developers page
# leads to a list of them.
RECORDS = (
    "docs/CHANGE_AUDIT_*.md",
    "docs/OWNER_DECISIONS.md",
    "docs/KNOWN_LIMITATIONS*.md",
    "docs/*_PLAN.md",
    "docs/*PLAN*.md",
    "docs/*REVIEW*.md",
    "docs/superpowers/*",
    "docs/changelog/*",
    "docs/training/*-release-changes.md",
    "docs/VIDEOS.md",
    "docs/images/*",
    # Lists of the same pages, and a note of where one went, written for GitHub.
    "docs/SCHEDULING_MODULE.md",
    "docs/README.md",
    "wiki/Home.md",
)
# Kept in the search and led to from the subjects and the Developers page.
NEWS = "wiki/Recent-Changes-*.md"
# Shown as a page for each problem (see problems.py).
PROBLEM_PAGES = (
    "docs/TROUBLESHOOTING.md",
    "docs/ERROR_CODES.md",
    "docs/ERROR_MESSAGES_COMPLETE.md",
    "docs/ERROR_MESSAGES_LOGO_UPLOAD.md",
)

# Names for pages whose own heading does not say enough in a list.
PAGE_NAMES = {
    "docs/training/GLOSSARY.md": "What the words mean",
    "docs/training/README.md": "Every training guide, in order",
    "docs/PLATOON_SETUP.md": "Set up platoons",
    "wiki/Scheduling-History-Import.md": "Import past shifts",
    "wiki/Administration-Pages.md": "How the administration pages are laid out",
    "wiki/Public-Programs.md": "Public education programs",
    "wiki/Inventory-NFC-Tags.md": "NFC tags for inventory",
    "docs/STOREFRONT_PAYPAL.md": "Match PayPal payments to orders",
    "docs/DROP_NOTIFICATIONS.md": "Notices when a member leaves",
    "wiki/Compliance-Configuration.md": "Set the requirements",
    "wiki/Deployment-Docker.md": "Docker",
    "wiki/Deployment-Unraid.md": "Unraid",
    "wiki/Deployment-Production.md": "A production server",
    "docs/deployment/unraid.md": "Unraid, in detail",
    "docs/deployment/aws.md": "AWS",
    "docs/deployment/aws-ecs.md": "AWS with ECS",
    "docs/deployment/azure.md": "Azure",
    "docs/deployment/digitalocean.md": "DigitalOcean",
    "docs/deployment/gcp.md": "Google Cloud",
    "docs/deployment/proxmox.md": "Proxmox",
    "docs/deployment/synology.md": "Synology NAS",
    "docs/DEPLOYMENT.md": "Every deployment option",
    "docs/DEPARTMENT_INSTALLS.md": "One install for each department",
    "docs/PORT_CONFIGURATION.md": "Change the ports",
    "wiki/Installation.md": "Install The Logbook",
    "wiki/Onboarding.md": "The setup wizard",
    "docs/ONBOARDING_FLOW.md": "Every screen of the setup wizard",
    "wiki/Configuration-Environment.md": "Environment settings",
    "wiki/Configuration-Modules.md": "Turn modules on and off",
    "wiki/Configuration-Security.md": "Security settings",
    "wiki/Role-System.md": "Roles and permissions",
    "docs/UPGRADING.md": "Upgrade your server",
    "wiki/Backup-Recovery.md": "Back up and restore",
    "docs/BACKUP.md": "Backups in detail",
    "wiki/Security-Overview.md": "Security at a glance",
    "docs/policies/README.md": "Policies to adapt for your department",
    "wiki/Quick-Reference.md": "Commands and addresses to keep at hand",
    "docs/EMAIL_DELIVERABILITY.md": "Keep email out of the spam folder",
    "docs/README.md": "Index of the repository's docs folder",
    "wiki/Home.md": "Front page of the GitHub wiki",
    "docs/changelog/README.md": "Older changes",
    "docs/ERROR_CODES.md": "How error codes work",
    "docs/ERROR_MESSAGES_LOGO_UPLOAD.md": "Messages when uploading a logo",
    "docs/TROUBLESHOOTING.md": "The full troubleshooting guide",
    "docs/ERROR_MESSAGES_COMPLETE.md": "Every error message on one page",
}

# Troubleshooting's sections -> the subject they are listed under. Written as
# the heading in lower case with dashes, without a date. Sections that are not
# listed go under "Everything else".
PROBLEM_SECTIONS = {
    "onboarding-issues": "first-setup",
    "email-smtp-configuration": "email",
    "user-account-issues": "getting-started",
    "member-management-issues": "members",
    "network-connection-problems": "running",
    "image-upload-issues": "documents",
    "database-migration-issues": "running",
    "security-session-management": "getting-started",
    "documents-module": "documents",
    "scheduling-module": "shifts",
    "facilities-module": "apparatus",
    "reports-module": "admin",
    "inventory-module-property-return-reports": "inventory",
    "training-module": "training",
    "notifications-module": "documents",
    "skills-testing-module-issues": "skills-tests",
    "public-outreach-request-pipeline-issues": "events",
    "admin-hours-module-issues": "admin-hours",
    "scheduling-shift-pattern-issues": "shifts",
    "backend-logging-observability": "running",
    "organization-settings-issues": "settings",
    "member-id-card-issues": "members",
    "dynamic-import-chunk-load-issues": "running",
    "platform-analytics-issues": "admin",
    "brute-force-rate-limiting-issues": "getting-started",
    "navigation-module-enablement-issues": "settings",
    "frontend-cache-refresh-issues": "running",
    "security-alert-audit-issues": "security",
    "accessibility-theme-issues": "phone",
    "email-notification-templates-issues": "email",
    "session-login-resilience-issues": "getting-started",
    "training-registry-import-issues": "training",
    "mysql-connection-resilience": "running",
    "prospective-members-module-issues": "applicants",
    "elections-module-issues": "elections",
    "meeting-minutes-module-issues": "events",
    "documents-module-issues": "documents",
    "events-module-issues": "events",
    "locations-kiosk-display": "events",
    "theme-display-issues": "phone",
    "dashboard-issues": "admin",
    "typescript-build-issues": "developers",
    "docker-compose-profile-issues": "install",
    "migration-issues-on-unraid": "upgrades",
    "database-migration-best-practices": "upgrades",
    "startup-sequence-issues": "install",
    "mobile-member-id-scanner-issues": "phone",
    "forms-module-integration-builder-issues": "documents",
    "pipeline-stage-reorder-new-stage-types": "applicants",
    "member-csv-import-issues": "members",
    "inventory-csv-import-issues": "inventory",
    "docker-frontend-build-issues": "install",
    "form-to-pipeline-integration-issues": "documents",
    "custom-event-categories-issues": "events",
    "inventory-charges-return-request-issues": "inventory",
    "barcode-label-printing-issues": "inventory",
    "training-recertification-competency-issues": "training",
    "compliance-officer-dashboard-issues": "compliance",
    "events-attendance-finalization-issues": "events",
    "recurring-event-pattern-issues": "events",
    "auth-cookie-lan-http-issues": "getting-started",
    "prospective-members-event-linking": "applicants",
    "dues-payment-waiver-issues": "finance",
    "salesforce-sync": "integrations",
    "cloudflare-email-platform": "email",
    "offline-queue-pending-sync": "phone",
    "training-attachments-exports": "training",
    "prospect-documents-the-coordinator-role-rename": "applicants",
    "oauth-sign-in-failures": "getting-started",
    "compliance-evaluation-period": "compliance",
    "login-blocked-until-configured": "first-setup",
    "inventory-impact-planner": "inventory",
    "training-pipelines-self-service-limits-alerts": "training",
    "shift-finalize-gates": "shifts",
    "messaging-escalation-acknowledgment": "documents",
    "field-encryption-upgrade": "security",
    "production-posture-compose-overrides": "install",
    "host-header-reverse-proxy-trust": "install",
    "db-redis-tls-verification": "security",
    "module_-_enabled-flags-do-nothing": "settings",
    "elections-eligibility-test-ballots-runoffs": "elections",
    "audit-log-retention-archival-shipping": "security",
    "privacy-rights-export-consent-anonymization": "privacy",
    "approvals-require-a-second-person": "admin",
    "last-administrator-lockout": "admin",
    "frontend-env-vars-that-do-nothing": "settings",
    "member-pii-visibility": "members",
    "member-delete-role-save-failures": "members",
    "web-push-notifications": "phone",
    "pages-crashing-to-the-error-boundary": "running",
    "skills-testing-attempts-conflicts-result-visibility": "skills-tests",
    "development-environment-tests-hooks-node-version": "developers",
    "container-docker-diagnostics": "running",
    "backend-service-diagnostics": "running",
    "frontend-browser-diagnostics": "running",
    "database-diagnostics": "running",
    "smtp-provider-compatibility": "email",
    # Error messages, by the headings of ERROR_MESSAGES_COMPLETE.md.
    "any-screen": "other",
    "signing-in-and-sessions": "getting-started",
    "passwords": "getting-started",
    "accounts": "members",
    "email-settings": "email",
    "setup-wizard": "first-setup",
    "inventory": "inventory",
    "reports": "admin",
}
# How a problem's own heading begins -> its subject, where the section around
# it is about something else.
PROBLEM_STARTS = (
    ("training:", "training"),
    ("voting:", "elections"),
    ("meeting:", "events"),
    ("membership", "members"),
    ("leave of absence", "members"),
    ("drop notification", "members"),
    ("prospect ", "applicants"),
    ("cannot reactivate member", "members"),
    ("loa created", "members"),
    ("rank validation", "members"),
    ("a member cannot be assigned", "shifts"),
    ("a failed check", "apparatus"),
    ("scheduled tasks", "running"),
    ("the physicals page", "medical"),
    ("event attachment download", "events"),
    ("external training provider", "training"),
    ("document upload", "documents"),
    ("photo upload", "documents"),
    ("production environment", "security"),
    ("bulk import limits", "members"),
    ("problem: finance", "finance"),
    ("problem: a finance", "finance"),
    ("problem: skills-testing", "skills-tests"),
    ("problem: ip security", "security"),
    ("problem: a new member cannot sign in", "getting-started"),
    ("problem: a scheduled task", "running"),
    ("problem: an upload larger", "install"),
    ("problem: the `production` profile", "install"),
    ("problem: the app is still reachable", "install"),
    ("problem: requests with no", "install"),
)
# Parts of the troubleshooting pages that are not problems to fix.
NOT_PROBLEMS = frozenset({
    "overview", "table-of-contents", "getting-started", "getting-help",
    "appendix-common-scenarios", "error-message-reference", "still-stuck",
    "complete-fresh-rebuild-nuclear-option", "expected-successful-state",
    "quick-diagnostic-checklist", "quick-commands-cheatsheet",
    "sample-public-education-programs", "available-report-types",
    "writing-an-error-message", "related-documentation", "logo-uploads",
    "api-documentation", "debugging-frontend", "run-all-migrations",
    "access-mysql-shell", "table-statistics", "checking-migration-status",
    "form-submission-sanitization", "logo-upload-issues", "onboarding-session",
    "backup-restore", "password-requirements", "common-api-errors",
})  # fmt: skip
# Problems told in several small sections, shown on one page.
ONE_PROBLEM = frozenset({
    "blank-page-react-wont-load", "container-wont-start", "container-health-checks",
    "smtp-authentication-failed",
})  # fmt: skip

PROBLEM_TITLES = {
    "smtp-authentication-failed": "The mail server refuses the username and password",
    "password-requirements-not-met": "A new password is refused",
    "understanding-request-ids": "Find one request in the logs",
    "container-health-checks": "A container is unhealthy",
    "container-networking": "Containers cannot reach each other",
    "resource-issues": "The server runs out of memory or disk",
    "port-conflicts": "A port is already in use",
    "container-conflict-cleanup": "A container name is already in use",
    "malformed-api-urls": "The browser asks for a broken address",
    "cors-errors": "The browser blocks requests (CORS)",
    "security-validations": "An image is refused",
    "purge-operation-safety": "Before you purge old applicants",
    "bulk-import-limits": "A bulk import is refused for its size",
    "production-environment-requirements": "The server refuses to start in production",
}

# What people say about a problem that its page does not: page -> words.
ALSO_SAID = {
    "fix/getting-started/incorrect-username-or-password": (
        "I cannot sign in", "forgot my password", "it will not take my password",
    ),
    "fix/getting-started/account-is-temporarily-locked": ("I cannot sign in", "I am locked out"),
    "fix/getting-started/lost-authenticator-device-and-out-of-recovery-codes": (
        "I cannot sign in", "I have a new phone",
    ),
    "fix/getting-started/session-expired-or-invalid": ("it keeps signing me out",),
    "fix/running/cannot-connect-to-server": ("the site is down", "it will not load"),
}  # fmt: skip
