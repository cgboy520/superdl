"""Baseline: every table, index and constraint of the schema.

Also the audit cleanup function `audit_log_prune(days)` (SECURITY DEFINER, refuses fewer than 30
days; the application role deletes audit rows only through it and `deploy/pg/roles.sql` grants
its execution), the fill factors of `rate_limit_counters` and `outbox_tasks`, and the preset legal
documents: the zh-CN terms, privacy policy and deletion notice published as version 1 and their
en-US templates as version 1 drafts.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f9bafdffecdd"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ZH_TERMS_TITLE = "SuperDL 用户协议"

ZH_TERMS_MD = """\
## 一、服务说明

SuperDL(下称「本平台」)向用户提供 GPU 容器实例租赁与配套存储服务,按量计费、按秒累计、
账单可自查。实例创建、计费起止均以平台实例事件流水为准。

## 二、账号与实名

用户须以本人手机号注册,并根据《网络安全法》要求在使用付费功能前完成实名认证。账号仅限本人使用,因转借、出售账号造成的损失由用户自行承担。

## 三、使用限制

禁止利用本平台从事任何违法活动;明确禁止虚拟货币挖矿、网络攻击、流量代理等行为,一经发现平台有权立即停止服务并冻结账号,情节严重的将报告有关部门。

## 四、计费与退款

实例按秒累计、按小时出账;关机即停 GPU 计费,数据盘按日计费。创建失败不产生费用。
余额不足时实例将自动关机并进入冻结与回收流程,具体参数以「费用中心」公示为准。

## 五、数据与备份

数据盘在实例释放后独立保留;欠费超过公示宽限期后平台有权回收并删除数据。用户应自行对重要数据保留副本,平台对因用户欠费回收导致的数据损失不承担责任。

## 六、服务变更与终止

平台因维护、升级需要暂停服务的,将提前公告。用户可随时释放实例并申请余额处理。本协议未尽事宜以平台公告为准。"""

ZH_PRIVACY_TITLE = "SuperDL 隐私政策"

ZH_PRIVACY_MD = """\
## 一、我们收集的信息

注册与登录:手机号、登录 IP、设备信息;实名认证:姓名与身份证号(仅用于三要素核验,
身份证号只保存脱敏形态,不存储原文);服务使用:SSH 公钥、实例操作记录、账单与资金流水。

## 二、信息的使用

上述信息仅用于:身份核验与账号安全(登录风控、验证码)、计费与开票、依法配合监管要求。我们不会将您的个人信息用于本政策载明目的之外的用途,不向第三方出售个人信息。

## 三、信息的存储与保护

数据存储于中华人民共和国境内。密码以 bcrypt 加盐哈希存储;身份证号仅存脱敏串;
全部管理操作留存审计日志。我们采取访问控制、传输加密(TLS)等措施保护您的信息。

## 四、信息的保留与删除

账号注销后,法律法规要求留存的日志与交易记录(如资金流水)将按法定期限保留,其余个人信息将删除或匿名化。验证码等临时数据在过期后定期清除。

## 五、您的权利

您可以查询、更正个人信息,设置余额预警阈值,或联系平台申请注销账号。对个人信息处理有异议的,可通过页脚联系方式与我们联系。"""

ZH_DELETION_NOTICE_TITLE = "数据删除说明"

ZH_DELETION_NOTICE_MD = """\
账号注销前请完整阅读本说明。注销一经执行不可撤销。

## 一、资源清空

名下实例须全部释放、数据盘须全部删除,否则注销将被驳回。实例释放后其本地盘数据不可恢复,请提前备份。

## 二、余额处理

钱包余额须先经「费用中心 · 退款」流程提现,余额非零的账号将被自动驳回。
退款到账后方可重新提交注销申请。

## 三、身份匿名化

注销执行后,手机号与实名信息将被匿名化,注销后不可恢复;该手机号可重新注册为新账号,但原账号数据不再关联。

## 四、法定保留

账本与账单按法定义务保留,但不再关联您的身份信息;依法要求留存的日志与交易记录在法定期限届满后删除或匿名化。

## 五、冷静期

提交申请后进入 7 天冷静期,期间可随时撤销;冷静期届满由管理员审核执行。"""

EN_TERMS_TITLE = "Terms of Service"

EN_TERMS_MD = """\
> Draft template seeded by the platform. Replace every bracketed placeholder and have counsel
> review the text before publishing.

## 1. The service

[Operator legal name] ("we", "the platform") rents GPU container instances and related storage
to registered users. Usage is metered per second and billed per hour; every charge is itemised in
the billing pages of your console. Instance lifecycle events recorded by the platform are the
authoritative record for when billing starts and stops.

## 2. Accounts

You must register with a working email address that you control and keep it current. Where the
platform indicates that a verified phone number or identity verification is required in your
region, you must complete it before using the affected features. Accounts are personal; you are
responsible for all activity under your credentials.

## 3. Acceptable use

You may not use the platform for unlawful activity, cryptocurrency mining, network attacks,
unsolicited traffic or proxying, or any activity that degrades the service for others. We may
suspend or terminate an account that violates these rules and may report unlawful activity to the
competent authorities.

## 4. Billing, balances and refunds

Fees are charged against your prepaid balance at the published prices. Stopping an instance stops
GPU billing; attached data disks are billed daily while they exist. Failed instance creations are
not charged. When a balance is exhausted the platform stops instances and starts the freeze and
reclamation process described in the console. Refunds of unused balance are handled through the
refund request flow and returned by the channel indicated there.

## 5. Data and backups

You are responsible for backing up your data. Data on released instances and deleted disks is
removed as described in the Data Deletion Notice. We do not access the contents of your instances
except as required to operate the service, investigate abuse or comply with law.

## 6. Availability and liability

The service is provided as is. To the extent permitted by law, our aggregate liability for any
claim is limited to the fees you paid for the affected service during the preceding [3] months.

## 7. Changes and termination

We may update these terms; material changes are announced in the console before they take effect.
You may close your account at any time through the account deletion flow.

## 8. Governing law

These terms are governed by the laws of [Jurisdiction]. Contact: [Contact email].
"""

EN_PRIVACY_TITLE = "Privacy Policy"

EN_PRIVACY_MD = """\
> Draft template seeded by the platform. Replace every bracketed placeholder and have counsel
> review the text before publishing.

## 1. Who we are

[Operator legal name] operates this platform and is the controller of the personal data described
here. Contact: [Contact email].

## 2. Data we collect

- Account data: email address, optional phone number, password hash, login timestamps and IP
  addresses.
- Identity verification data where required in your region: the name you submit, a masked copy of
  the identity number and a keyed digest of it; the plaintext number is never stored.
- Billing data: orders, payment channel references, balances, invoices and refund requests.
- Usage data: instance and disk lifecycle events, metering samples, support tickets and audit
  records of the actions you take in the console.

## 3. Why we process it

To provide and bill the service, to secure accounts and prevent abuse, to meet legal and tax
obligations, and to answer your support requests. We do not sell personal data.

## 4. Sharing

Data is shared with the processors that operate the service on our behalf: payment channels,
email and SMS delivery providers, human-verification and identity-verification providers, and our
hosting and monitoring infrastructure. Each processor only receives the data needed for its role.

## 5. Retention

Account data is kept while your account exists and deleted or anonymised after account deletion,
except for records we must keep for accounting, tax or legal reasons, which are kept for [N]
years. Instance data is removed as described in the Data Deletion Notice.

## 6. Security

Data is encrypted in transit; secrets and identity digests are encrypted or hashed at rest; access
is limited to staff who need it and every administrative action is audited.

## 7. Your rights

Depending on your jurisdiction you may access, correct, export or delete your data and object to
certain processing. Use the account settings or contact [Contact email].

## 8. Changes

We announce material changes to this policy in the console before they take effect.
"""

EN_DELETION_NOTICE_TITLE = "Data Deletion Notice"

EN_DELETION_NOTICE_MD = """\
> Draft template seeded by the platform. Replace every bracketed placeholder and have counsel
> review the text before publishing.

## Instances

Releasing an instance deletes its system disk immediately; the data cannot be recovered afterwards.

## Data disks

Deleting a data disk removes the volume and its data. Disks attached to an unpaid, frozen instance
are reclaimed after the freeze period shown in the console.

## Account deletion

You can request account deletion from the account settings. Requests wait for a cooling-off period
of [N] hours, during which you can cancel. Deletion requires that no instances or disks remain and
that any remaining balance has been refunded. When the request is executed, your login handles and
identity data are anonymised and the account can no longer sign in.

## What we keep

Orders, invoices, ledger entries and audit records are retained for [N] years to satisfy accounting
and legal obligations; they no longer reference your login handles.

## Backups

Platform backups are rotated within [N] days; data deleted from the live system ages out of backups
on that schedule.
"""

ZH_EFFECTIVE_NOTE = "系统预置"
EN_EFFECTIVE_NOTE = "Seeded template — review with counsel before publishing"

AUDIT_LOG_PRUNE_FN = """
CREATE OR REPLACE FUNCTION audit_log_prune(days integer) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE deleted bigint;
BEGIN
  IF days IS NULL OR days < 30 THEN
    RAISE EXCEPTION 'audit_log_prune: days must be >= 30 (got %)', days;
  END IF;
  DELETE FROM audit_log WHERE created_at < now() - make_interval(days => days);
  GET DIAGNOSTICS deleted = ROW_COUNT;
  RETURN deleted;
END;
$$;
"""

_GRANT_AUDIT_LOG_PRUNE = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'superdl_app') THEN
    GRANT EXECUTE ON FUNCTION audit_log_prune(integer) TO superdl_app;
  END IF;
END
$$;
"""


def _create_tables_1() -> None:
    """account_deletion_requests … data_disks."""
    op.create_table(
        "account_deletion_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=256), nullable=False),
        sa.Column(
            "requested_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("processed_by", sa.Integer(), nullable=True),
        sa.Column("processed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("note", sa.String(length=512), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'rejected', 'cancelled')",
            name=op.f("ck_account_deletion_requests_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_deletion_requests")),
    )
    op.create_index(
        op.f("ix_account_deletion_requests_status"),
        "account_deletion_requests",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_account_deletion_requests_user_id"),
        "account_deletion_requests",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "uq_account_deletion_requests_pending_user",
        "account_deletion_requests",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "admin_adjustments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reason", sa.String(length=256), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount <> 0", name=op.f("ck_admin_adjustments_amount_nonzero")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_adjustments")),
        sa.UniqueConstraint(
            "created_by", "user_id", "idempotency_key", name="uq_admin_adjustments_idem_scope"
        ),
    )
    op.create_index(
        op.f("ix_admin_adjustments_user_id"), "admin_adjustments", ["user_id"], unique=False
    )
    op.create_table(
        "admin_alerts",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("rule", sa.String(length=128), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("labels", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("runbook_url", sa.String(length=512), nullable=True),
        sa.Column("target_kind", sa.String(length=16), nullable=True),
        sa.Column("target_id", sa.String(length=128), nullable=True),
        sa.Column("audience", sa.String(length=16), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_fired_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("resolved_reason", sa.String(length=16), nullable=True),
        sa.Column("occurrences", sa.Integer(), server_default="1", nullable=False),
        sa.Column("acked_by", sa.Integer(), nullable=True),
        sa.Column("acked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('condition', 'notice')", name=op.f("ck_admin_alerts_kind")),
        sa.CheckConstraint(
            "source IN ('alertmanager', 'platform')", name=op.f("ck_admin_alerts_source")
        ),
        sa.CheckConstraint("state IN ('firing', 'resolved')", name=op.f("ck_admin_alerts_state")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_alerts")),
        sa.UniqueConstraint("dedup_key", name=op.f("uq_admin_alerts_dedup_key")),
    )
    op.create_index("ix_admin_alerts_rule", "admin_alerts", ["rule"], unique=False)
    op.create_index(
        "ix_admin_alerts_state_severity_id",
        "admin_alerts",
        ["state", "severity", "id"],
        unique=False,
    )
    op.create_table(
        "admin_users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("token_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("totp_secret", sa.String(length=255), nullable=True),
        sa.Column("totp_enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("totp_recovery", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_totp_timestep", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_users")),
        sa.UniqueConstraint("username", name=op.f("uq_admin_users_username")),
    )
    op.create_table(
        "announcements",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("reached", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('published', 'revoked')", name=op.f("ck_announcements_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcements")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_announcements_idempotency_key")),
    )
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("action_key", sa.String(length=96), nullable=True),
        sa.Column("category", sa.String(length=16), server_default="tenant", nullable=False),
        sa.Column("target", sa.String(length=256), nullable=True),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("result", sa.Integer(), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=256), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index(op.f("ix_audit_log_action"), "audit_log", ["action"], unique=False)
    op.create_index("ix_audit_log_actor_id_id", "audit_log", ["actor_id", "id"], unique=False)
    op.create_index("ix_audit_log_category_id", "audit_log", ["category", "id"], unique=False)
    op.create_index(op.f("ix_audit_log_created_at"), "audit_log", ["created_at"], unique=False)
    op.create_table(
        "balance_ledger",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("balance_after", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("ref_type", sa.String(length=32), nullable=True),
        sa.Column("ref_id", sa.String(length=64), nullable=True),
        sa.Column("remark", sa.String(length=256), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "ref_type IS NULL OR ref_type IN ('bill_hourly', 'bill_daily_disk', 'order', "
            "'adjustment', 'refund_request', 'subscription', 'org_transfer', 'bill_public_ip')",
            name=op.f("ck_balance_ledger_ref_type"),
        ),
        sa.CheckConstraint("amount <> 0", name=op.f("ck_balance_ledger_amount_nonzero")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_balance_ledger")),
    )
    op.create_index(op.f("ix_balance_ledger_user_id"), "balance_ledger", ["user_id"], unique=False)
    op.create_index(
        "ix_balance_ledger_user_id_id", "balance_ledger", ["user_id", "id"], unique=False
    )
    op.create_table(
        "billing_identity",
        sa.Column("id", sa.SmallInteger(), autoincrement=False, nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("locked_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_billing_identity_singleton")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_billing_identity")),
    )
    op.create_table(
        "bills_daily_disk",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("disk_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("size_gb", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_bills_daily_disk_amount_nonneg")),
        sa.CheckConstraint("size_gb >= 0", name=op.f("ck_bills_daily_disk_size_nonneg")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bills_daily_disk")),
        sa.UniqueConstraint("disk_id", "day", name=op.f("uq_bills_daily_disk_disk_id_day")),
    )
    op.create_index(
        "ix_bills_daily_disk_user_day", "bills_daily_disk", ["user_id", "day"], unique=False
    )
    op.create_index(
        op.f("ix_bills_daily_disk_user_id"), "bills_daily_disk", ["user_id"], unique=False
    )
    op.create_table(
        "bills_hourly",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("hour_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("seconds_used", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("gpu_count", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_bills_hourly_amount_nonneg")),
        sa.CheckConstraint(
            "seconds_used >= 0 AND seconds_used <= 3600", name=op.f("ck_bills_hourly_seconds_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bills_hourly")),
        sa.UniqueConstraint(
            "instance_id", "hour_start", name=op.f("uq_bills_hourly_instance_id_hour_start")
        ),
    )
    op.create_index(
        op.f("ix_bills_hourly_hour_start"), "bills_hourly", ["hour_start"], unique=False
    )
    op.create_index(
        "ix_bills_hourly_user_hour", "bills_hourly", ["user_id", "hour_start"], unique=False
    )
    op.create_index(op.f("ix_bills_hourly_user_id"), "bills_hourly", ["user_id"], unique=False)
    op.create_index("ix_bills_hourly_user_id_id", "bills_hourly", ["user_id", "id"], unique=False)
    op.create_table(
        "bills_public_ip",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("binding_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("period_end", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_bills_public_ip_amount_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bills_public_ip")),
        sa.UniqueConstraint(
            "binding_id", "period_start", name=op.f("uq_bills_public_ip_binding_id_period_start")
        ),
    )
    op.create_index(
        op.f("ix_bills_public_ip_created_at"), "bills_public_ip", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_bills_public_ip_user_id"), "bills_public_ip", ["user_id"], unique=False
    )
    op.create_table(
        "cluster_status",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("api_reachable", sa.Boolean(), nullable=False),
        sa.Column("k8s_version", sa.String(length=64), nullable=True),
        sa.Column("distro", sa.String(length=16), nullable=True),
        sa.Column("hami_ready", sa.Boolean(), nullable=False),
        sa.Column("dcgm_present", sa.Boolean(), nullable=False),
        sa.Column("kps_present", sa.Boolean(), nullable=False),
        sa.Column("gpu_operator_present", sa.Boolean(), nullable=False),
        sa.Column("kata_runtimeclass", sa.Boolean(), nullable=False),
        sa.Column("nvidia_runtimeclass", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("gateway_ready", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("cert_manager_ready", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("nodes_ready", sa.Integer(), server_default="0", nullable=False),
        sa.Column("nodes_total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("ceph_csi_ready", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("pools", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("pools_ready", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("component_facts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("runtime_overheads", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("probed_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_cluster_status_singleton")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cluster_status")),
    )
    op.create_table(
        "custom_images",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("tag", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=True),
        sa.Column("shared_with_org", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("archive_format", sa.String(length=8), nullable=False),
        sa.Column("upload_bytes", sa.BigInteger(), nullable=False),
        sa.Column("chunk_bytes", sa.Integer(), nullable=False),
        sa.Column("chunks_total", sa.Integer(), nullable=False),
        sa.Column("received_bitmap", sa.LargeBinary(), nullable=False),
        sa.Column("first_chunk_sha256", sa.String(length=64), nullable=False),
        sa.Column("upload_expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("progress_bytes", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("import_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("import_finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("error_key", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("image_ref", sa.String(length=256), nullable=True),
        sa.Column("digest", sa.String(length=80), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("unpacked_bytes", sa.BigInteger(), nullable=True),
        sa.Column("architecture", sa.String(length=16), nullable=True),
        sa.Column("os", sa.String(length=16), nullable=True),
        sa.Column("entrypoint", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("cmd", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("exposed_ports", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("dev_ready", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("layers", sa.Integer(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "archive_format IN ('tar', 'tar.gz', 'zip')",
            name=op.f("ck_custom_images_archive_format"),
        ),
        sa.CheckConstraint(
            "status IN ('uploading', 'importing', 'ready', 'failed', 'deleting')",
            name=op.f("ck_custom_images_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_images")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_custom_images_user_id_idempotency_key")
        ),
        sa.UniqueConstraint(
            "user_id", "name", "tag", name=op.f("uq_custom_images_user_id_name_tag")
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_custom_images_uuid")),
    )
    op.create_index(
        op.f("ix_custom_images_image_ref"), "custom_images", ["image_ref"], unique=False
    )
    op.create_index(op.f("ix_custom_images_status"), "custom_images", ["status"], unique=False)
    op.create_index(op.f("ix_custom_images_user_id"), "custom_images", ["user_id"], unique=False)
    op.create_table(
        "data_disks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("size_gb", sa.Integer(), nullable=False),
        sa.Column("price_gb_month", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("mount_path", sa.String(length=64), server_default="/data", nullable=False),
        sa.Column("grace_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("grace_ended_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("frozen_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("provisioned", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("ceph_path", sa.String(length=255), nullable=True),
        sa.Column("bytes_used", sa.BigInteger(), nullable=True),
        sa.Column("usage_checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_disks")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_data_disks_user_id_idempotency_key")
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_data_disks_uuid")),
    )
    op.create_index(op.f("ix_data_disks_status"), "data_disks", ["status"], unique=False)
    op.create_index(op.f("ix_data_disks_user_id"), "data_disks", ["user_id"], unique=False)
    op.create_index(
        "uq_data_disks_user_mount_path",
        "data_disks",
        ["user_id", "mount_path"],
        unique=True,
        postgresql_where=sa.text("status <> 'deleted'"),
    )


def _create_tables_2() -> None:
    """fabric_accounts … notifications."""
    op.create_table(
        "fabric_accounts",
        sa.Column("user_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("vlan", sa.Integer(), nullable=False),
        sa.Column("subnet", sa.String(length=18), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_fabric_accounts")),
        sa.UniqueConstraint("subnet", name=op.f("uq_fabric_accounts_subnet")),
        sa.UniqueConstraint("vlan", name=op.f("uq_fabric_accounts_vlan")),
    )
    op.create_table(
        "fabric_addresses",
        sa.Column("instance_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("instance_id", name=op.f("pk_fabric_addresses")),
        sa.UniqueConstraint("user_id", "address", name=op.f("uq_fabric_addresses_user_id_address")),
    )
    op.create_index(
        op.f("ix_fabric_addresses_user_id"), "fabric_addresses", ["user_id"], unique=False
    )
    op.create_table(
        "health_checks",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("section", sa.String(length=16), nullable=False),
        sa.Column("journeys", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("causes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("target", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("observed_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("since", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("evaluated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_health_checks")),
    )
    op.create_table(
        "health_transitions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("check_key", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=12), nullable=True),
        sa.Column("to_state", sa.String(length=12), nullable=False),
        sa.Column("cause_code", sa.String(length=96), nullable=True),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_health_transitions")),
    )
    op.create_index("ix_health_transitions_at", "health_transitions", ["at"], unique=False)
    op.create_index(
        "ix_health_transitions_check_key_at",
        "health_transitions",
        ["check_key", "at"],
        unique=False,
    )
    op.create_table(
        "images",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("framework", sa.String(length=32), nullable=False),
        sa.Column("framework_version", sa.String(length=32), nullable=False),
        sa.Column("python_version", sa.String(length=16), nullable=False),
        sa.Column("cuda_version", sa.String(length=16), nullable=False),
        sa.Column("image_ref", sa.String(length=256), nullable=False),
        sa.Column("prewarm_enabled", sa.Boolean(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("download_bytes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("download_ref", sa.String(length=256), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_images")),
        sa.UniqueConstraint("image_ref", name=op.f("uq_images_image_ref")),
    )
    op.create_table(
        "instance_events",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=16), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_instance_events")),
    )
    op.create_index(
        op.f("ix_instance_events_created_at"), "instance_events", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_instance_events_instance_id"), "instance_events", ["instance_id"], unique=False
    )
    op.create_index(
        "ix_instance_events_instance_id_id", "instance_events", ["instance_id", "id"], unique=False
    )
    op.create_table(
        "instances",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("price_hourly", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("gpu_count", sa.Integer(), nullable=False),
        sa.Column("image_ref", sa.String(length=256), nullable=False),
        sa.Column("market", sa.String(length=16), server_default="on_demand", nullable=False),
        sa.Column("workload_type", sa.String(length=8), server_default="dev", nullable=False),
        sa.Column("service_id", sa.Integer(), nullable=True),
        sa.Column("service_revision", sa.Integer(), nullable=True),
        sa.Column("service_slug", sa.String(length=32), nullable=True),
        sa.Column("service_port", sa.Integer(), nullable=True),
        sa.Column("health_path", sa.String(length=128), nullable=True),
        sa.Column("container_command", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("container_args", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("with_ssh", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("env_encrypted", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("k8s_namespace", sa.String(length=64), nullable=False),
        sa.Column("node_name", sa.String(length=253), nullable=True),
        sa.Column("internal_ip", sa.String(length=45), nullable=True),
        sa.Column(
            "ports", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "node_ports",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("jupyter_token", sa.String(length=160), nullable=False),
        sa.Column("authorized_keys", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "data_disk_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("system_disk_path", sa.String(length=255), nullable=True),
        sa.Column("system_disk_bytes_used", sa.BigInteger(), nullable=True),
        sa.Column("disk_usage_checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("frozen_deadline", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("unready_since", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(workload_type = 'service') = (service_id IS NOT NULL)",
            name=op.f("ck_instances_service_shape"),
        ),
        sa.CheckConstraint(
            "market IN ('on_demand', 'spot', 'subscription')", name=op.f("ck_instances_market")
        ),
        sa.CheckConstraint(
            "status IN ('creating', 'running', 'stopping', 'stopped', 'starting', 'frozen', "
            "'releasing', 'released', 'failed')",
            name=op.f("ck_instances_status"),
        ),
        sa.CheckConstraint(
            "workload_type IN ('dev', 'service')", name=op.f("ck_instances_workload_type")
        ),
        sa.CheckConstraint("gpu_count >= 0", name=op.f("ck_instances_gpu_count_nonneg")),
        sa.CheckConstraint(
            "service_port IS NULL OR (service_port BETWEEN 1 AND 65535 AND service_port NOT IN "
            "(22, 8888))",
            name=op.f("ck_instances_service_port"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_instances")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_instances_user_id_idempotency_key")
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_instances_uuid")),
    )
    op.create_index(op.f("ix_instances_service_id"), "instances", ["service_id"], unique=False)
    op.create_index(op.f("ix_instances_status"), "instances", ["status"], unique=False)
    op.create_index(op.f("ix_instances_user_id"), "instances", ["user_id"], unique=False)
    op.create_index("ix_instances_user_id_id", "instances", ["user_id", "id"], unique=False)
    op.create_table(
        "invoice_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("title_type", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=True),
        sa.Column("email", sa.String(length=128), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("invoice_no", sa.String(length=64), nullable=True),
        sa.Column("reject_reason", sa.String(length=256), nullable=True),
        sa.Column("issued_by", sa.Integer(), nullable=True),
        sa.Column("issued_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'issued', 'rejected')", name=op.f("ck_invoice_requests_status")
        ),
        sa.CheckConstraint(
            "title_type IN ('personal', 'company')", name=op.f("ck_invoice_requests_title_type")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_invoice_requests_amount_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_requests")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_invoice_requests_user_id_idempotency_key")
        ),
    )
    op.create_index(
        op.f("ix_invoice_requests_status"), "invoice_requests", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_invoice_requests_user_id"), "invoice_requests", ["user_id"], unique=False
    )
    op.create_index(
        "uq_invoice_requests_active_period",
        "invoice_requests",
        ["user_id", "period"],
        unique=True,
        postgresql_where=sa.text("status IN ('submitted', 'issued')"),
    )
    op.create_table(
        "legal_doc_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("doc_key", sa.String(length=32), nullable=False),
        sa.Column("locale", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("effective_note", sa.String(length=512), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("published_by", sa.Integer(), nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name=op.f("ck_legal_doc_versions_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_legal_doc_versions")),
        sa.UniqueConstraint(
            "doc_key",
            "locale",
            "version",
            name=op.f("uq_legal_doc_versions_doc_key_locale_version"),
        ),
    )
    op.create_index(
        op.f("ix_legal_doc_versions_status"), "legal_doc_versions", ["status"], unique=False
    )
    op.create_index(
        "uq_legal_doc_versions_one_published",
        "legal_doc_versions",
        ["doc_key", "locale"],
        unique=True,
        postgresql_where=sa.text("status = 'published'"),
    )
    op.create_table(
        "mig_layouts",
        sa.Column("gpu_model", sa.String(length=32), nullable=False),
        sa.Column("profile", sa.String(length=16), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("gpu_model", name=op.f("pk_mig_layouts")),
    )
    op.create_table(
        "net_gateways",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("protocol", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("secrets_encrypted", sa.Text(), nullable=False),
        sa.Column("public_key", sa.String(length=64), nullable=True),
        sa.Column("tunnel_up", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("tunnel_changed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("pod_phase", sa.String(length=32), nullable=True),
        sa.Column("checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "org_id IS NULL OR jsonb_typeof(config -> 'l3') = 'object'",
            name=op.f("ck_net_gateways_org_l3"),
        ),
        sa.CheckConstraint(
            "protocol IN ('wireguard', 'ipsec', 'openvpn', 'openconnect')",
            name=op.f("ck_net_gateways_protocol"),
        ),
        sa.CheckConstraint("status IN ('active', 'deleting')", name=op.f("ck_net_gateways_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_net_gateways")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_net_gateways_user_id_idempotency_key")
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_net_gateways_uuid")),
    )
    op.create_index(op.f("ix_net_gateways_org_id"), "net_gateways", ["org_id"], unique=False)
    op.create_index(op.f("ix_net_gateways_status"), "net_gateways", ["status"], unique=False)
    op.create_index(op.f("ix_net_gateways_user_id"), "net_gateways", ["user_id"], unique=False)
    op.create_index(
        "uq_net_gateways_org_id_name",
        "net_gateways",
        ["org_id", "name"],
        unique=True,
        postgresql_where=sa.text("org_id IS NOT NULL"),
    )
    op.create_index(
        "uq_net_gateways_user_id_name",
        "net_gateways",
        ["user_id", "name"],
        unique=True,
        postgresql_where=sa.text("org_id IS NULL"),
    )
    op.create_table(
        "node_enrollments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("progress_token_hash", sa.String(length=64), nullable=True),
        sa.Column("guard_token_hash", sa.String(length=64), nullable=True),
        sa.Column("tier", sa.String(length=16), nullable=False),
        sa.Column("pool", sa.String(length=8), nullable=True),
        sa.Column("hostname", sa.String(length=253), nullable=True),
        sa.Column("note", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("phase", sa.String(length=32), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=32), nullable=True),
        sa.Column("node_name", sa.String(length=253), nullable=True),
        sa.Column("reported_ip", sa.String(length=64), nullable=True),
        sa.Column("os_info", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("gpu_info", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("last_report_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("joined_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_enrollments")),
        sa.UniqueConstraint(
            "created_by",
            "idempotency_key",
            name=op.f("uq_node_enrollments_created_by_idempotency_key"),
        ),
        sa.UniqueConstraint("guard_token_hash", name=op.f("uq_node_enrollments_guard_token_hash")),
        sa.UniqueConstraint(
            "progress_token_hash", name=op.f("uq_node_enrollments_progress_token_hash")
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_node_enrollments_token_hash")),
    )
    op.create_index(
        op.f("ix_node_enrollments_status"), "node_enrollments", ["status"], unique=False
    )
    op.create_table(
        "node_removals",
        sa.Column("node_name", sa.String(length=253), nullable=False),
        sa.Column("removed_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("node_name", name=op.f("pk_node_removals")),
    )
    op.create_table(
        "node_specs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("node_name", sa.String(length=253), nullable=False),
        sa.Column("pool", sa.String(length=8), nullable=True),
        sa.Column("labels_applied", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("gpu_model_raw", sa.String(length=128), nullable=True),
        sa.Column("gpu_model", sa.String(length=32), nullable=True),
        sa.Column("gpu_count", sa.Integer(), nullable=False),
        sa.Column(
            "gpu_cards",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("vram_gb", sa.Integer(), nullable=False),
        sa.Column("vcpu", sa.Integer(), nullable=False),
        sa.Column("mem_gb", sa.Integer(), nullable=False),
        sa.Column("disk_gb", sa.Integer(), nullable=False),
        sa.Column("tenant_cpu_m", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tenant_mem_mi", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tenant_disk_gi", sa.Integer(), server_default="0", nullable=False),
        sa.Column("fabric_vfs", sa.Integer(), server_default="0", nullable=False),
        sa.Column("driver_version", sa.String(length=32), nullable=True),
        sa.Column("cuda_version", sa.String(length=16), nullable=True),
        sa.Column("arch", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("infra", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("desired_unschedulable", sa.Boolean(), nullable=True),
        sa.Column("mig_profile", sa.String(length=16), nullable=True),
        sa.Column("mig_slices", sa.Integer(), server_default="0", nullable=False),
        sa.Column("mig_state", sa.String(length=16), nullable=True),
        sa.Column("removed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_seen", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_node_specs")),
        sa.UniqueConstraint("node_name", name=op.f("uq_node_specs_node_name")),
    )
    op.create_index(op.f("ix_node_specs_status"), "node_specs", ["status"], unique=False)
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=True),
        sa.Column("target_kind", sa.String(length=16), nullable=True),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="published", nullable=False),
        sa.Column("dedup_key", sa.String(length=128), nullable=True),
        sa.Column("read_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("dedup_key", name=op.f("uq_notifications_dedup_key")),
    )
    op.create_index(op.f("ix_notifications_type"), "notifications", ["type"], unique=False)
    op.create_index(op.f("ix_notifications_user_id"), "notifications", ["user_id"], unique=False)


def _create_tables_3() -> None:
    """orders … storage_status."""
    op.create_table(
        "orders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_no", sa.String(length=40), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("channel", sa.String(length=16), nullable=False),
        sa.Column("channel_txn_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("backfill_idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("payment_url", sa.String(length=2048), nullable=True),
        sa.Column("channel_ref", sa.String(length=128), nullable=True),
        sa.Column("paid_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("channel_reversed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("channel_reversal_resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("channel_reversal_action", sa.String(length=16), nullable=True),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "channel_reversal_action IS NULL OR channel_reversal_action IN ('release', "
            "'chargeback')",
            name=op.f("ck_orders_reversal_action"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'paid', 'failed', 'closed')", name=op.f("ck_orders_status")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_orders_amount_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_orders")),
        sa.UniqueConstraint(
            "backfill_idempotency_key", name=op.f("uq_orders_backfill_idempotency_key")
        ),
        sa.UniqueConstraint("channel_txn_id", name=op.f("uq_orders_channel_txn_id")),
        sa.UniqueConstraint("order_no", name=op.f("uq_orders_order_no")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_orders_user_id_idempotency_key")
        ),
    )
    op.create_index(op.f("ix_orders_status"), "orders", ["status"], unique=False)
    op.create_index(op.f("ix_orders_user_id"), "orders", ["user_id"], unique=False)
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dissolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'dissolved')", name=op.f("ck_organizations_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organizations")),
        sa.UniqueConstraint("code", name=op.f("uq_organizations_code")),
        sa.UniqueConstraint(
            "created_by",
            "idempotency_key",
            name=op.f("uq_organizations_created_by_idempotency_key"),
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_organizations_uuid")),
    )
    op.create_index(
        op.f("ix_organizations_created_by"), "organizations", ["created_by"], unique=False
    )
    op.create_index(op.f("ix_organizations_status"), "organizations", ["status"], unique=False)
    op.create_table(
        "outbox_tasks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("retries", sa.Integer(), nullable=False),
        sa.Column(
            "next_retry_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'done', 'dead', 'discarded')",
            name=op.f("ck_outbox_tasks_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_tasks")),
    )
    op.create_index(
        op.f("ix_outbox_tasks_next_retry_at"), "outbox_tasks", ["next_retry_at"], unique=False
    )
    op.create_index(op.f("ix_outbox_tasks_status"), "outbox_tasks", ["status"], unique=False)
    op.create_index(
        "ix_outbox_tasks_status_next_retry_at_id",
        "outbox_tasks",
        ["status", "next_retry_at", "id"],
        unique=False,
    )
    op.create_index(op.f("ix_outbox_tasks_type"), "outbox_tasks", ["type"], unique=False)
    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_platform_settings")),
    )
    op.create_table(
        "public_ips",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("bind_address", sa.String(length=15), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('available', 'disabled')", name=op.f("ck_public_ips_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_public_ips")),
        sa.UniqueConstraint("address", name=op.f("uq_public_ips_address")),
        sa.UniqueConstraint("bind_address", name=op.f("uq_public_ips_bind_address")),
    )
    op.create_table(
        "rate_limit_counters",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("window_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_rate_limit_counters")),
    )
    op.create_table(
        "reconcile_checkpoints",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("last_ledger_id", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_reconcile_checkpoints")),
    )
    op.create_table(
        "refund_requests",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("refund_no", sa.String(length=20), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("order_no", sa.String(length=40), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("reason", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("review_by", sa.Integer(), nullable=True),
        sa.Column("review_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("review_comment", sa.String(length=256), nullable=True),
        sa.Column("payout_channel", sa.String(length=32), nullable=True),
        sa.Column("payout_ref", sa.String(length=128), nullable=True),
        sa.Column("payout_by", sa.Integer(), nullable=True),
        sa.Column("payout_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("wallet_entry_id", sa.BigInteger(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("payout_idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("payout_request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'paid', 'cancelled')",
            name=op.f("ck_refund_requests_status"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_refund_requests_amount_positive")),
        sa.CheckConstraint(
            "payout_by IS NULL OR review_by IS NULL OR payout_by <> review_by",
            name=op.f("ck_refund_requests_payout_not_reviewer"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refund_requests")),
        sa.UniqueConstraint("refund_no", name=op.f("uq_refund_requests_refund_no")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_refund_requests_user_id_idempotency_key")
        ),
    )
    op.create_index(op.f("ix_refund_requests_status"), "refund_requests", ["status"], unique=False)
    op.create_index(
        op.f("ix_refund_requests_user_id"), "refund_requests", ["user_id"], unique=False
    )
    op.create_index(
        "uq_refund_requests_active_order",
        "refund_requests",
        ["order_no"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'approved')"),
    )
    op.create_table(
        "scheduled_job_runs",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("component", sa.String(length=16), nullable=False),
        sa.Column("period_seconds", sa.Integer(), nullable=False),
        sa.Column("last_started_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_error_type", sa.String(length=128), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("last_duration_ms", sa.Integer(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_worker_id", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_scheduled_job_runs")),
    )
    op.create_table(
        "service_api_keys",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("service_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("last_used_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service_api_keys")),
        sa.UniqueConstraint("key_hash", name=op.f("uq_service_api_keys_key_hash")),
    )
    op.create_index(
        op.f("ix_service_api_keys_service_id"), "service_api_keys", ["service_id"], unique=False
    )
    op.create_index(
        op.f("ix_service_api_keys_user_id"), "service_api_keys", ["user_id"], unique=False
    )
    op.create_table(
        "service_heartbeats",
        sa.Column("instance_id", sa.String(length=128), nullable=False),
        sa.Column("component", sa.String(length=16), nullable=False),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("startup_warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("instance_id", "component", name=op.f("pk_service_heartbeats")),
    )
    op.create_index(
        op.f("ix_service_heartbeats_last_seen_at"),
        "service_heartbeats",
        ["last_seen_at"],
        unique=False,
    )
    op.create_table(
        "services",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("public_slug", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("protocol", sa.String(length=8), server_default="http", nullable=False),
        sa.Column("require_api_key", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("desired_state", sa.String(length=8), server_default="running", nullable=False),
        sa.Column("current_instance_id", sa.Integer(), nullable=True),
        sa.Column("rollout_instance_id", sa.Integer(), nullable=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "desired_state IN ('running', 'stopped')", name=op.f("ck_services_desired_state")
        ),
        sa.CheckConstraint("protocol IN ('http')", name=op.f("ck_services_protocol")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_services")),
        sa.UniqueConstraint("public_slug", name=op.f("uq_services_public_slug")),
    )
    op.create_index(op.f("ix_services_user_id"), "services", ["user_id"], unique=False)
    op.create_index("ix_services_user_id_id", "services", ["user_id", "id"], unique=False)
    op.create_table(
        "settlement_gaps",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("window_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("object_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settlement_gaps")),
        sa.UniqueConstraint(
            "kind",
            "window_start",
            "object_id",
            name=op.f("uq_settlement_gaps_kind_window_start_object_id"),
        ),
    )
    op.create_table(
        "settlement_watermarks",
        sa.Column("key", sa.String(length=16), nullable=False),
        sa.Column("settled_through", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_settlement_watermarks")),
    )
    op.create_table(
        "skus",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("gpu_model", sa.String(length=32), nullable=False),
        sa.Column("display_model", sa.String(length=32), nullable=True),
        sa.Column("tier", sa.String(length=16), nullable=False),
        sa.Column("mig_profile", sa.String(length=32), nullable=True),
        sa.Column("gpu_cores_pct", sa.Integer(), nullable=False),
        sa.Column("vram_gb", sa.Integer(), nullable=False),
        sa.Column("vcpu", sa.Integer(), nullable=False),
        sa.Column("mem_gb", sa.Integer(), nullable=False),
        sa.Column("disk_gb", sa.Integer(), nullable=False),
        sa.Column("price_hourly", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("max_gpus_per_instance", sa.Integer(), nullable=False),
        sa.Column("cuda_max", sa.String(length=16), nullable=True),
        sa.Column("period_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("spot_enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skus")),
    )
    op.create_index(op.f("ix_skus_gpu_model"), "skus", ["gpu_model"], unique=False)
    op.create_index(op.f("ix_skus_status"), "skus", ["status"], unique=False)
    op.create_index(op.f("ix_skus_tier"), "skus", ["tier"], unique=False)
    op.create_index(
        "uq_skus_business_key",
        "skus",
        ["gpu_model", "tier", "mig_profile", "gpu_cores_pct", "vcpu", "mem_gb"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "ssh_keys",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("public_key", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ssh_keys")),
        sa.UniqueConstraint("user_id", "fingerprint", name=op.f("uq_ssh_keys_user_id_fingerprint")),
    )
    op.create_index(op.f("ix_ssh_keys_user_id"), "ssh_keys", ["user_id"], unique=False)
    op.create_table(
        "storage_status",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("group_bytes_used", sa.BigInteger(), nullable=True),
        sa.Column("group_bytes_quota", sa.BigInteger(), nullable=True),
        sa.Column("checked_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_storage_status")),
    )


def _create_tables_4() -> None:
    """subscriptions … net_gateway_forwards."""
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("sku_id", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(length=8), nullable=False),
        sa.Column("period_count", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("amount_paid", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("auto_renew", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("renewed_from_id", sa.Integer(), nullable=True),
        sa.Column("warned_for_expiry", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "period IN ('day', 'week', 'month', 'year')", name=op.f("ck_subscriptions_period")
        ),
        sa.CheckConstraint(
            "status IN ('active', 'expired', 'cancelled')", name=op.f("ck_subscriptions_status")
        ),
        sa.CheckConstraint("amount_paid >= 0", name=op.f("ck_subscriptions_amount_nonneg")),
        sa.CheckConstraint(
            "period_count >= 1", name=op.f("ck_subscriptions_period_count_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscriptions")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_subscriptions_user_id_idempotency_key")
        ),
    )
    op.create_index(
        "ix_subscriptions_active_expiry",
        "subscriptions",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        op.f("ix_subscriptions_expires_at"), "subscriptions", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_subscriptions_instance_id"), "subscriptions", ["instance_id"], unique=False
    )
    op.create_index(op.f("ix_subscriptions_status"), "subscriptions", ["status"], unique=False)
    op.create_index(op.f("ix_subscriptions_user_id"), "subscriptions", ["user_id"], unique=False)
    op.create_index(
        "uq_subscriptions_active_instance",
        "subscriptions",
        ["instance_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "tickets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ticket_no", sa.String(length=20), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("subject", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("instance_uuid", sa.String(length=32), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("closed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "category IN ('instance', 'billing', 'data', 'account', 'other')",
            name=op.f("ck_tickets_category"),
        ),
        sa.CheckConstraint(
            "status IN ('open', 'pending_staff', 'pending_user', 'resolved', 'closed')",
            name=op.f("ck_tickets_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tickets")),
        sa.UniqueConstraint("ticket_no", name=op.f("uq_tickets_ticket_no")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_tickets_user_id_idempotency_key")
        ),
    )
    op.create_index(op.f("ix_tickets_status"), "tickets", ["status"], unique=False)
    op.create_index(op.f("ix_tickets_user_id"), "tickets", ["user_id"], unique=False)
    op.create_table(
        "usage_hourly",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("hour_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("gpu_util_avg", sa.Double(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_usage_hourly")),
        sa.UniqueConstraint(
            "instance_id", "hour_start", name=op.f("uq_usage_hourly_instance_id_hour_start")
        ),
    )
    op.create_index(
        op.f("ix_usage_hourly_hour_start"), "usage_hourly", ["hour_start"], unique=False
    )
    op.create_index(
        op.f("ix_usage_hourly_instance_id"), "usage_hourly", ["instance_id"], unique=False
    )
    op.create_table(
        "used_refresh_tokens",
        sa.Column("jti", sa.String(length=32), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "used_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("consumed_via", sa.String(length=16), nullable=True),
        sa.Column("replaced_refresh_jti", sa.String(length=32), nullable=True),
        sa.Column("replaced_access_jti", sa.String(length=32), nullable=True),
        sa.Column("replaced_iat", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("jti", name=op.f("pk_used_refresh_tokens")),
    )
    op.create_index(
        op.f("ix_used_refresh_tokens_expires_at"),
        "used_refresh_tokens",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "user_consents",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("doc_key", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "accepted_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("client_ip", sa.String(length=45), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_consents")),
    )
    op.create_index(op.f("ix_user_consents_user_id"), "user_consents", ["user_id"], unique=False)
    op.create_table(
        "user_quota_overrides",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("max_gpus", sa.Integer(), nullable=True),
        sa.Column("max_instances", sa.Integer(), nullable=True),
        sa.Column("max_disks", sa.Integer(), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_quota_overrides")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("email_verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("phone", sa.String(length=20), nullable=True),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("managed_org_id", sa.Integer(), nullable=True),
        sa.Column("login_disabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("password_change_required", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("password_hash", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("low_balance_warn_hours", sa.Integer(), nullable=False),
        sa.Column("token_version", sa.Integer(), nullable=False),
        sa.Column("kyc_status", sa.String(length=16), nullable=False),
        sa.Column("kyc_name", sa.String(length=128), nullable=True),
        sa.Column("kyc_identity_masked", sa.String(length=32), nullable=True),
        sa.Column("kyc_identity_hmac", sa.String(length=64), nullable=True),
        sa.Column("kyc_provider", sa.String(length=32), nullable=True),
        sa.Column("kyc_ref", sa.String(length=128), nullable=True),
        sa.Column("kyc_verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("kyc_pending_state", sa.String(length=16), nullable=True),
        sa.Column("kyc_pending_nonce", sa.String(length=32), nullable=True),
        sa.Column("kyc_pending_ref", sa.String(length=128), nullable=True),
        sa.Column("kyc_pending_name", sa.String(length=128), nullable=True),
        sa.Column("kyc_pending_identity_masked", sa.String(length=32), nullable=True),
        sa.Column("kyc_pending_identity_hmac", sa.String(length=64), nullable=True),
        sa.Column("kyc_pending_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index(
        op.f("ix_users_kyc_identity_hmac"), "users", ["kyc_identity_hmac"], unique=False
    )
    op.create_index(op.f("ix_users_managed_org_id"), "users", ["managed_org_id"], unique=False)
    op.create_index(
        "ix_users_status_not_active",
        "users",
        ["status"],
        unique=False,
        postgresql_where=sa.text("status <> 'active'"),
    )
    op.create_index(
        "uq_users_email",
        "users",
        ["email"],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
    )
    op.create_index(
        "uq_users_phone",
        "users",
        ["phone"],
        unique=True,
        postgresql_where=sa.text("phone IS NOT NULL"),
    )
    op.create_index(
        "uq_users_username",
        "users",
        ["username"],
        unique=True,
        postgresql_where=sa.text("username IS NOT NULL"),
    )
    op.create_table(
        "verification_codes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(length=8), nullable=False),
        sa.Column("target", sa.String(length=254), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("used_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_codes")),
    )
    op.create_index(
        "ix_verification_codes_channel_target",
        "verification_codes",
        ["channel", "target"],
        unique=False,
    )
    op.create_table(
        "wallets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("balance", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("frozen", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("frozen >= 0", name=op.f("ck_wallets_frozen_nonneg")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wallets")),
        sa.UniqueConstraint("user_id", name=op.f("uq_wallets_user_id")),
    )
    op.create_table(
        "image_node_cache",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("image_id", sa.Integer(), nullable=False),
        sa.Column("node_name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("cached_ref", sa.String(length=256), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["image_id"],
            ["images.id"],
            name=op.f("fk_image_node_cache_image_id_images"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_image_node_cache")),
        sa.UniqueConstraint(
            "image_id", "node_name", name=op.f("uq_image_node_cache_image_id_node_name")
        ),
    )
    op.create_index(
        op.f("ix_image_node_cache_image_id"), "image_node_cache", ["image_id"], unique=False
    )
    op.create_index(
        op.f("ix_image_node_cache_status"), "image_node_cache", ["status"], unique=False
    )
    op.create_table(
        "net_gateway_attachments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("gateway_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("public_key", sa.String(length=44), nullable=False),
        sa.Column("private_key_encrypted", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["gateway_id"],
            ["net_gateways.id"],
            name=op.f("fk_net_gateway_attachments_gateway_id_net_gateways"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_net_gateway_attachments")),
        sa.UniqueConstraint(
            "gateway_id", "address", name=op.f("uq_net_gateway_attachments_gateway_id_address")
        ),
        sa.UniqueConstraint("instance_id", name=op.f("uq_net_gateway_attachments_instance_id")),
    )
    op.create_index(
        op.f("ix_net_gateway_attachments_gateway_id"),
        "net_gateway_attachments",
        ["gateway_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_net_gateway_attachments_user_id"),
        "net_gateway_attachments",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "net_gateway_forwards",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("gateway_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("target_host", sa.String(length=253), nullable=True),
        sa.Column("target_port", sa.Integer(), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(kind = 'intranet') = (target_host IS NOT NULL AND instance_id IS NULL)",
            name=op.f("ck_net_gateway_forwards_kind_shape"),
        ),
        sa.CheckConstraint(
            "kind IN ('intranet', 'instance')", name=op.f("ck_net_gateway_forwards_kind")
        ),
        sa.ForeignKeyConstraint(
            ["gateway_id"],
            ["net_gateways.id"],
            name=op.f("fk_net_gateway_forwards_gateway_id_net_gateways"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_net_gateway_forwards")),
        sa.UniqueConstraint("user_id", "name", name=op.f("uq_net_gateway_forwards_user_id_name")),
    )
    op.create_index(
        op.f("ix_net_gateway_forwards_gateway_id"),
        "net_gateway_forwards",
        ["gateway_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_net_gateway_forwards_instance_id"),
        "net_gateway_forwards",
        ["instance_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_net_gateway_forwards_user_id"), "net_gateway_forwards", ["user_id"], unique=False
    )
    op.create_index(
        "uq_net_gateway_forwards_listen_port",
        "net_gateway_forwards",
        ["gateway_id", "port"],
        unique=True,
        postgresql_where=sa.text("kind = 'instance'"),
    )


def _create_tables_5() -> None:
    """node_allocations … ticket_messages."""
    op.create_table(
        "node_allocations",
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("node_name", sa.String(length=253), nullable=False),
        sa.Column("pool", sa.String(length=8), nullable=False),
        sa.Column("gpus", sa.Integer(), nullable=False),
        sa.Column("gpu_cores_pct", sa.Integer(), nullable=False),
        sa.Column("vram_mb", sa.Integer(), nullable=False),
        sa.Column("cards", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cpu_m", sa.Integer(), nullable=False),
        sa.Column("mem_mi", sa.Integer(), nullable=False),
        sa.Column("fabric_vf", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["instance_id"],
            ["instances.id"],
            name=op.f("fk_node_allocations_instance_id_instances"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("instance_id", name=op.f("pk_node_allocations")),
    )
    op.create_index(
        op.f("ix_node_allocations_node_name"), "node_allocations", ["node_name"], unique=False
    )
    op.create_table(
        "org_invitations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("handle", sa.String(length=254), nullable=False),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("remark", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("invited_by", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("responded_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('admin', 'member')", name=op.f("ck_org_invitations_role")),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'revoked', 'expired')",
            name=op.f("ck_org_invitations_status"),
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_org_invitations_org_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_invitations")),
        sa.UniqueConstraint("uuid", name=op.f("uq_org_invitations_uuid")),
    )
    op.create_index(
        "ix_org_invitations_handle_pending",
        "org_invitations",
        ["handle"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(op.f("ix_org_invitations_org_id"), "org_invitations", ["org_id"], unique=False)
    op.create_index(
        "uq_org_invitations_pending",
        "org_invitations",
        ["org_id", "handle"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "org_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("remark", sa.String(length=64), nullable=True),
        sa.Column("invited_by", sa.Integer(), nullable=True),
        sa.Column("consent_version", sa.String(length=16), nullable=False),
        sa.Column(
            "joined_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'admin', 'member')", name=op.f("ck_org_members_role")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_org_members_org_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_members")),
        sa.UniqueConstraint("user_id", name=op.f("uq_org_members_user_id")),
    )
    op.create_index(op.f("ix_org_members_org_id"), "org_members", ["org_id"], unique=False)
    op.create_index(
        "uq_org_members_owner",
        "org_members",
        ["org_id"],
        unique=True,
        postgresql_where=sa.text("role = 'owner'"),
    )
    op.create_table(
        "org_mounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("ceph_path", sa.String(length=255), nullable=False),
        sa.Column("ceph_user", sa.String(length=64), nullable=False),
        sa.Column("key_encrypted", sa.Text(), nullable=False),
        sa.Column("read_only", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('checking', 'ready', 'failed')", name=op.f("ck_org_mounts_status")
        ),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_org_mounts_org_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_mounts")),
        sa.UniqueConstraint("org_id", "name", name=op.f("uq_org_mounts_org_id_name")),
        sa.UniqueConstraint("uuid", name=op.f("uq_org_mounts_uuid")),
    )
    op.create_index(op.f("ix_org_mounts_org_id"), "org_mounts", ["org_id"], unique=False)
    op.create_table(
        "org_transfers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("from_user_id", sa.Integer(), nullable=False),
        sa.Column("to_user_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("kind IN ('allocate', 'reclaim')", name=op.f("ck_org_transfers_kind")),
        sa.CheckConstraint("amount > 0", name=op.f("ck_org_transfers_amount_positive")),
        sa.ForeignKeyConstraint(
            ["org_id"], ["organizations.id"], name=op.f("fk_org_transfers_org_id_organizations")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_org_transfers")),
        sa.UniqueConstraint(
            "created_by",
            "idempotency_key",
            name=op.f("uq_org_transfers_created_by_idempotency_key"),
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_org_transfers_uuid")),
    )
    op.create_index(op.f("ix_org_transfers_org_id"), "org_transfers", ["org_id"], unique=False)
    op.create_table(
        "public_ip_bindings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("uuid", sa.String(length=32), nullable=False),
        sa.Column("public_ip_id", sa.Integer(), nullable=True),
        sa.Column("address", sa.String(length=15), nullable=False),
        sa.Column("bind_address", sa.String(length=15), nullable=False),
        sa.Column("instance_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("paid_through", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("warned_for", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("release_reason", sa.String(length=24), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("released_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'releasing', 'released')",
            name=op.f("ck_public_ip_bindings_status"),
        ),
        sa.ForeignKeyConstraint(
            ["public_ip_id"],
            ["public_ips.id"],
            name=op.f("fk_public_ip_bindings_public_ip_id_public_ips"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_public_ip_bindings")),
        sa.UniqueConstraint(
            "user_id", "idempotency_key", name=op.f("uq_public_ip_bindings_user_id_idempotency_key")
        ),
        sa.UniqueConstraint("uuid", name=op.f("uq_public_ip_bindings_uuid")),
    )
    op.create_index(
        op.f("ix_public_ip_bindings_address"), "public_ip_bindings", ["address"], unique=False
    )
    op.create_index(
        op.f("ix_public_ip_bindings_instance_id"),
        "public_ip_bindings",
        ["instance_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_public_ip_bindings_status"), "public_ip_bindings", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_public_ip_bindings_user_id"), "public_ip_bindings", ["user_id"], unique=False
    )
    op.create_index(
        "uq_public_ip_bindings_live_instance",
        "public_ip_bindings",
        ["instance_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'released'"),
    )
    op.create_index(
        "uq_public_ip_bindings_live_public_ip",
        "public_ip_bindings",
        ["public_ip_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'released'"),
    )
    op.create_table(
        "ticket_messages",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("ticket_id", sa.Integer(), nullable=False),
        sa.Column("sender_kind", sa.String(length=8), nullable=False),
        sa.Column("sender_id", sa.Integer(), nullable=False),
        sa.Column("body", sa.String(length=4000), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "sender_kind IN ('user', 'staff')", name=op.f("ck_ticket_messages_sender_kind")
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"], ["tickets.id"], name=op.f("fk_ticket_messages_ticket_id_tickets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ticket_messages")),
    )
    op.create_index(
        op.f("ix_ticket_messages_ticket_id"), "ticket_messages", ["ticket_id"], unique=False
    )


def _audit_log_prune() -> None:
    op.execute(AUDIT_LOG_PRUNE_FN)
    op.execute("REVOKE ALL ON FUNCTION audit_log_prune(integer) FROM PUBLIC")
    op.execute(_GRANT_AUDIT_LOG_PRUNE)


def _storage_parameters() -> None:
    op.execute("ALTER TABLE rate_limit_counters SET (fillfactor=80)")
    op.execute("ALTER TABLE outbox_tasks SET (fillfactor=85)")


def _seed_legal_documents() -> None:
    versions = sa.table(
        "legal_doc_versions",
        sa.column("doc_key", sa.String),
        sa.column("locale", sa.String),
        sa.column("version", sa.Integer),
        sa.column("title", sa.String),
        sa.column("content_md", sa.Text),
        sa.column("status", sa.String),
        sa.column("effective_note", sa.String),
        sa.column("published_at", sa.TIMESTAMP(timezone=True)),
    )
    published = [
        {
            "doc_key": doc_key,
            "locale": "zh-CN",
            "version": 1,
            "title": title,
            "content_md": content_md,
            "status": "published",
            "effective_note": ZH_EFFECTIVE_NOTE,
            "published_at": datetime.now(UTC),
        }
        for doc_key, title, content_md in (
            ("terms", ZH_TERMS_TITLE, ZH_TERMS_MD),
            ("privacy", ZH_PRIVACY_TITLE, ZH_PRIVACY_MD),
            ("deletion_notice", ZH_DELETION_NOTICE_TITLE, ZH_DELETION_NOTICE_MD),
        )
    ]
    drafts = [
        {
            "doc_key": doc_key,
            "locale": "en-US",
            "version": 1,
            "title": title,
            "content_md": content_md,
            "status": "draft",
            "effective_note": EN_EFFECTIVE_NOTE,
            "published_at": None,
        }
        for doc_key, title, content_md in (
            ("terms", EN_TERMS_TITLE, EN_TERMS_MD),
            ("privacy", EN_PRIVACY_TITLE, EN_PRIVACY_MD),
            ("deletion_notice", EN_DELETION_NOTICE_TITLE, EN_DELETION_NOTICE_MD),
        )
    ]
    op.bulk_insert(versions, published + drafts)


def upgrade() -> None:
    _create_tables_1()
    _create_tables_2()
    _create_tables_3()
    _create_tables_4()
    _create_tables_5()
    _storage_parameters()
    _audit_log_prune()
    _seed_legal_documents()


def downgrade() -> None:
    raise RuntimeError("downgrade is not supported: restore from backup")
