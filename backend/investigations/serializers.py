import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (
    Customer,
    CustomerContact,
    Investigation,
    UserProfile,
    Project,
    RelatedIncident,
    ExternalResearch,
    LessonLearned,
    EvidenceItem,
    EvidenceScreenshot,
    EvidencePcap,
    get_or_create_user_profile,
    get_user_display_name,
    get_user_role,
    is_valid_pk_int,
    sync_user_flags_for_role,
)
from .permissions import (
    build_user_permissions_summary,
    can_actor_modify_user,
    can_user_delete_evidence_item,
    can_user_delete_screenshot,
    can_user_delete_pcap,
    validate_user_management_action,
)
from .reports import collect_mitre_summary

User = get_user_model()

ALLOWED_LINK_SCHEMES = {'http', 'https'}


def _sanitize_payload_strings(mapping):
    """Copies incoming serializer mapping while stripping NUL bytes from string fields."""
    if not hasattr(mapping, 'copy'):
        return mapping
    copied = mapping.copy()
    for key in list(copied.keys()):
        val = copied.get(key)
        if isinstance(val, str) and '\x00' in val:
            copied[key] = val.replace('\x00', '')
    return copied


def validate_safe_link(value: str) -> str:
    """
    Validates analyst-supplied URLs/links to prevent stored XSS (`javascript:`, `data:`, `vbscript:`)
    and header/control character injection while preserving standard `http(s)://` and relative links.
    """
    if value is None:
        return ""
    cleaned = str(value).replace('\x00', '').strip()
    if not cleaned:
        return ""
    if any(ch in cleaned for ch in ('\r', '\n')):
        raise serializers.ValidationError("Links cannot contain newline characters.")
    if cleaned.startswith('/'):
        if cleaned.startswith('//'):
            raise serializers.ValidationError("Protocol-relative URLs are not permitted; use https:// or http://.")
        return cleaned
    # Detect explicit URI scheme before the first '/', '?', or '#'
    scheme_match = re.match(r'^([A-Za-z][A-Za-z0-9+.-]*):', cleaned)
    if scheme_match:
        scheme = scheme_match.group(1).lower()
        if scheme not in ALLOWED_LINK_SCHEMES:
            raise serializers.ValidationError(
                f"Unsupported or unsafe URL scheme '{scheme}:'. Only http:// and https:// links are allowed."
            )
        parsed = urlsplit(cleaned)
        if not parsed.netloc:
            raise serializers.ValidationError("Enter a valid http:// or https:// URL.")
    elif ':' in cleaned.split('/')[0]:
        raise serializers.ValidationError("Enter a valid http:// or https:// URL.")
    return cleaned


def _resolve_investigation_reference(data):
    """
    Normalizes legacy `project` alias and human-readable `INV######` codes into a valid
    `Investigation` integer primary key on incoming serializer data.
    """
    data = _sanitize_payload_strings(data)
    if 'project' in data and 'investigation' not in data:
        data['investigation'] = data['project']
    inv_val = data.get('investigation')
    if inv_val is not None and inv_val != '':
        inv_str = str(inv_val).strip()
        if inv_str.upper().startswith('INV') or not is_valid_pk_int(inv_str):
            inv_obj = Investigation.objects.filter(investigation_id__iexact=inv_str).first()
            if inv_obj:
                data['investigation'] = inv_obj.pk
            else:
                raise serializers.ValidationError({
                    'investigation': f"Investigation with ID '{inv_str}' does not exist."
                })
        else:
            data['investigation'] = int(inv_str)
    return data


class AuthUserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    role_display = serializers.SerializerMethodField()
    display_name = serializers.SerializerMethodField()
    preferred_display_name = serializers.SerializerMethodField()
    job_role = serializers.SerializerMethodField()
    pronouns = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'email',
            'first_name',
            'last_name',
            'display_name',
            'preferred_display_name',
            'job_role',
            'pronouns',
            'avatar_url',
            'role',
            'role_display',
            'is_active',
            'last_login',
            'date_joined',
            'permissions',
        ]
        read_only_fields = fields

    def get_role(self, obj) -> str:
        return get_user_role(obj)

    def get_role_display(self, obj) -> str:
        profile = get_or_create_user_profile(obj)
        return profile.get_role_display()

    def get_display_name(self, obj) -> str:
        return get_user_display_name(obj)

    def get_preferred_display_name(self, obj) -> str:
        return get_or_create_user_profile(obj).preferred_display_name or ""

    def get_job_role(self, obj) -> str:
        return get_or_create_user_profile(obj).job_role or ""

    def get_pronouns(self, obj) -> str:
        return get_or_create_user_profile(obj).pronouns or ""

    def get_avatar_url(self, obj) -> str:
        profile = get_or_create_user_profile(obj)
        if not profile.avatar:
            return ""
        return f"{settings.MEDIA_URL}{profile.avatar.name}"

    def get_permissions(self, obj) -> dict:
        return build_user_permissions_summary(obj)


class ManagedUserSerializer(serializers.ModelSerializer):
    role = serializers.ChoiceField(
        choices=UserProfile.ROLE_CHOICES,
        default=UserProfile.ROLE_ANALYST,
        write_only=False,
    )
    role_display = serializers.SerializerMethodField()
    display_name = serializers.SerializerMethodField()
    preferred_display_name = serializers.CharField(
        required=False,
        allow_blank=True,
    )
    job_role = serializers.CharField(
        required=False,
        allow_blank=True,
    )
    pronouns = serializers.CharField(
        required=False,
        allow_blank=True,
    )
    avatar_url = serializers.SerializerMethodField()
    password = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=False,
        style={'input_type': 'password'},
    )
    can_actor_modify = serializers.SerializerMethodField()
    is_self = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'email',
            'first_name',
            'last_name',
            'display_name',
            'preferred_display_name',
            'job_role',
            'pronouns',
            'avatar_url',
            'role',
            'role_display',
            'is_active',
            'password',
            'last_login',
            'date_joined',
            'can_actor_modify',
            'is_self',
        ]
        read_only_fields = [
            'id',
            'display_name',
            'avatar_url',
            'role_display',
            'last_login',
            'date_joined',
            'can_actor_modify',
            'is_self',
        ]

    def to_representation(self, instance):
        profile = get_or_create_user_profile(instance)
        instance.role = profile.role
        instance.preferred_display_name = profile.preferred_display_name
        instance.job_role = profile.job_role
        instance.pronouns = profile.pronouns
        return super().to_representation(instance)

    def get_role_display(self, obj) -> str:
        return get_or_create_user_profile(obj).get_role_display()

    def get_display_name(self, obj) -> str:
        return get_user_display_name(obj)

    def get_avatar_url(self, obj) -> str:
        profile = get_or_create_user_profile(obj)
        if not profile.avatar:
            return ""
        return f"{settings.MEDIA_URL}{profile.avatar.name}"

    def get_can_actor_modify(self, obj) -> bool:
        request = self.context.get('request')
        if not request or not request.user or not request.user.is_authenticated:
            return False
        if request.user.pk == obj.pk and get_user_role(request.user) == UserProfile.ROLE_ADMIN:
            return False
        return can_actor_modify_user(request.user, obj)

    def get_is_self(self, obj) -> bool:
        request = self.context.get('request')
        return bool(request and request.user and request.user.pk == obj.pk)

    def validate(self, attrs):
        request = self.context.get('request')
        actor = request.user if request else None
        requested_role = attrs.get('role')
        requested_is_active = attrs.get('is_active')

        if self.instance is None:
            if not attrs.get('password'):
                raise serializers.ValidationError({'password': 'A password is required when creating a user.'})
            role_to_check = requested_role or UserProfile.ROLE_ANALYST
            if actor:
                validate_user_management_action(
                    actor=actor,
                    target_user=None,
                    requested_role=role_to_check,
                    requested_is_active=requested_is_active,
                )
            temp_user = User(
                username=attrs.get('username', ''),
                email=attrs.get('email', ''),
                first_name=attrs.get('first_name', ''),
                last_name=attrs.get('last_name', ''),
            )
            try:
                validate_password(attrs['password'], user=temp_user)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'password': list(exc.messages)})
        else:
            if actor:
                validate_user_management_action(
                    actor=actor,
                    target_user=self.instance,
                    requested_role=requested_role,
                    requested_is_active=requested_is_active,
                )
            if 'password' in attrs:
                try:
                    validate_password(attrs['password'], user=self.instance)
                except DjangoValidationError as exc:
                    raise serializers.ValidationError({'password': list(exc.messages)})

        return attrs

    def create(self, validated_data):
        role = validated_data.pop('role', UserProfile.ROLE_ANALYST)
        preferred_display_name = validated_data.pop('preferred_display_name', '')
        job_role = validated_data.pop('job_role', '')
        pronouns = validated_data.pop('pronouns', '')
        password = validated_data.pop('password')
        is_super = role == UserProfile.ROLE_SUPER_ADMIN
        user = User(
            username=validated_data['username'],
            email=validated_data.get('email', ''),
            first_name=validated_data.get('first_name', ''),
            last_name=validated_data.get('last_name', ''),
            is_active=validated_data.get('is_active', True),
            is_superuser=is_super,
            is_staff=is_super,
        )
        user.set_password(password)
        user.save()
        profile = get_or_create_user_profile(user)
        profile.role = role
        profile.preferred_display_name = preferred_display_name
        profile.job_role = job_role
        profile.pronouns = pronouns
        profile.save(update_fields=['role', 'preferred_display_name', 'job_role', 'pronouns', 'updated_at'])
        sync_user_flags_for_role(user, role)
        return user

    def update(self, instance, validated_data):
        role = validated_data.pop('role', None)
        preferred_display_name = validated_data.pop('preferred_display_name', None)
        job_role = validated_data.pop('job_role', None)
        pronouns = validated_data.pop('pronouns', None)
        password = validated_data.pop('password', None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        if password:
            instance.set_password(password)

        instance.save()

        profile = get_or_create_user_profile(instance)
        changed = False
        if role is not None and profile.role != role:
            profile.role = role
            changed = True
        if preferred_display_name is not None and profile.preferred_display_name != preferred_display_name:
            profile.preferred_display_name = preferred_display_name
            changed = True
        if job_role is not None and profile.job_role != job_role:
            profile.job_role = job_role
            changed = True
        if pronouns is not None and profile.pronouns != pronouns:
            profile.pronouns = pronouns
            changed = True
        if changed:
            profile.save()

        sync_user_flags_for_role(instance, profile.role)
        return instance


class EvidenceScreenshotSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()
    filename = serializers.SerializerMethodField()
    created_by_username = serializers.SerializerMethodField()
    can_actor_delete = serializers.SerializerMethodField()

    class Meta:
        model = EvidenceScreenshot
        fields = [
            'id',
            'evidence',
            'image',
            'image_url',
            'filename',
            'caption',
            'analyst_name',
            'created_by',
            'created_by_username',
            'can_actor_delete',
            'uploaded_at',
        ]
        read_only_fields = [
            'id',
            'created_by',
            'created_by_username',
            'can_actor_delete',
            'uploaded_at',
            'image_url',
            'filename',
        ]

    def get_image_url(self, obj):
        if not obj.image:
            return ""
        return f"{settings.MEDIA_URL}{obj.image.name}"

    def get_filename(self, obj):
        if not obj.image:
            return ""
        return os.path.basename(obj.image.name)

    def get_created_by_username(self, obj) -> str:
        if obj.created_by_id and obj.created_by:
            return obj.created_by.username
        return ""

    def get_can_actor_delete(self, obj) -> bool:
        request = self.context.get('request')
        if not request or not request.user or not request.user.is_authenticated:
            return False
        return can_user_delete_screenshot(request.user, obj)


class EvidencePcapSerializer(serializers.ModelSerializer):
    file_url = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    filename = serializers.SerializerMethodField()
    file_size = serializers.SerializerMethodField()
    created_by_username = serializers.SerializerMethodField()
    can_actor_delete = serializers.SerializerMethodField()

    class Meta:
        model = EvidencePcap
        fields = [
            'id',
            'evidence',
            'file',
            'file_url',
            'download_url',
            'filename',
            'file_size',
            'description',
            'analyst_name',
            'created_by',
            'created_by_username',
            'can_actor_delete',
            'uploaded_at',
        ]
        read_only_fields = [
            'id',
            'created_by',
            'created_by_username',
            'can_actor_delete',
            'uploaded_at',
            'file_url',
            'download_url',
            'filename',
            'file_size',
        ]

    def get_file_url(self, obj) -> str:
        if not obj.file:
            return ""
        return f"{settings.MEDIA_URL}{obj.file.name}"

    def get_download_url(self, obj) -> str:
        if not obj.file:
            return ""
        return f"{settings.MEDIA_URL}{obj.file.name}?download=1"

    def get_filename(self, obj) -> str:
        if not obj.file:
            return ""
        return os.path.basename(obj.file.name)

    def get_file_size(self, obj) -> int:
        try:
            if obj.file and obj.file.storage.exists(obj.file.name):
                return int(obj.file.size)
        except Exception:
            pass
        return 0

    def get_created_by_username(self, obj) -> str:
        if obj.created_by_id and obj.created_by:
            return obj.created_by.username
        return ""

    def get_can_actor_delete(self, obj) -> bool:
        request = self.context.get('request')
        if not request or not request.user or not request.user.is_authenticated:
            return False
        return can_user_delete_pcap(request.user, obj)


class EvidenceItemSerializer(serializers.ModelSerializer):
    investigation = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
    )
    project = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
        write_only=True,
    )
    screenshots = EvidenceScreenshotSerializer(many=True, read_only=True)
    pcaps = EvidencePcapSerializer(many=True, read_only=True)
    evidence_type_display = serializers.CharField(
        source='get_evidence_type_display',
        read_only=True,
    )
    created_by_username = serializers.SerializerMethodField()
    can_actor_delete = serializers.SerializerMethodField()

    class Meta:
        model = EvidenceItem
        fields = [
            'id',
            'investigation',
            'project',
            'evidence_type',
            'evidence_type_display',
            'analyst_name',
            'created_by',
            'created_by_username',
            'can_actor_delete',
            'timestamp',
            'end_timestamp',
            'summary',
            'affected_asset',
            'affected_user',
            'user_created_by_attacker',
            'malicious_hosts_ips',
            'commands_run',
            'mitre_tactic',
            'mitre_technique',
            'related_log_link',
            'search_result_link',
            'search_query_link',
            'notes',
            'is_key_evidence',
            'screenshots',
            'pcaps',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'created_by',
            'created_by_username',
            'can_actor_delete',
            'created_at',
            'updated_at',
            'evidence_type_display',
            'screenshots',
            'pcaps',
        ]

    def to_internal_value(self, data):
        return super().to_internal_value(_resolve_investigation_reference(data))

    def validate_related_log_link(self, value):
        return validate_safe_link(value)

    def validate_search_result_link(self, value):
        return validate_safe_link(value)

    def validate_search_query_link(self, value):
        return validate_safe_link(value)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        inv_code = getattr(instance.investigation, 'investigation_id', '') if instance.investigation else ''
        ret['investigation_id'] = inv_code
        ret['investigation_code'] = inv_code
        ret['project'] = instance.investigation_id
        return ret

    def create(self, validated_data):
        if 'project' in validated_data and 'investigation' not in validated_data:
            validated_data['investigation'] = validated_data.pop('project')
        elif 'project' in validated_data:
            validated_data.pop('project')
        return super().create(validated_data)

    def get_created_by_username(self, obj) -> str:
        if obj.created_by_id and obj.created_by:
            return obj.created_by.username
        return ""

    def get_can_actor_delete(self, obj) -> bool:
        request = self.context.get('request')
        if not request or not request.user or not request.user.is_authenticated:
            return False
        return can_user_delete_evidence_item(request.user, obj)


class RelatedIncidentSerializer(serializers.ModelSerializer):
    investigation = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
    )
    project = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
        write_only=True,
    )

    class Meta:
        model = RelatedIncident
        fields = [
            'id',
            'investigation',
            'project',
            'title',
            'link',
            'analyst_name',
            'created_at',
        ]
        read_only_fields = ['id', 'created_at']

    def to_internal_value(self, data):
        return super().to_internal_value(_resolve_investigation_reference(data))

    def validate_link(self, value):
        return validate_safe_link(value)

    def create(self, validated_data):
        if 'project' in validated_data and 'investigation' not in validated_data:
            validated_data['investigation'] = validated_data.pop('project')
        elif 'project' in validated_data:
            validated_data.pop('project')
        return super().create(validated_data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        inv_code = getattr(instance.investigation, 'investigation_id', '') if instance.investigation else ''
        ret['investigation_id'] = inv_code
        ret['investigation_code'] = inv_code
        ret['project'] = instance.investigation_id
        return ret


class CustomerContactSerializer(serializers.ModelSerializer):
    customer = serializers.PrimaryKeyRelatedField(
        queryset=Customer.objects.all(),
        required=False,
    )
    project = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
        write_only=True,
    )
    customer_name = serializers.CharField(source='customer.name', read_only=True)
    escalation_tier_display = serializers.CharField(source='get_escalation_tier_display', read_only=True)
    is_primary_escalation = serializers.BooleanField(read_only=True)

    class Meta:
        model = CustomerContact
        fields = [
            'id',
            'customer',
            'project',
            'customer_name',
            'name',
            'escalation_tier',
            'escalation_tier_display',
            'is_primary_escalation',
            'notes',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'customer_name',
            'escalation_tier_display',
            'is_primary_escalation',
            'created_at',
            'updated_at',
        ]

    def to_internal_value(self, data):
        data = _sanitize_payload_strings(data)
        cust_val = data.get('customer')
        if cust_val is not None and cust_val != '':
            cust_str = str(cust_val).strip()
            if not is_valid_pk_int(cust_str):
                cust_obj = Customer.objects.filter(customer_id__iexact=cust_str).first()
                if cust_obj:
                    data['customer'] = cust_obj.pk
                else:
                    raise serializers.ValidationError({
                        'customer': f"Customer with code '{cust_str}' does not exist."
                    })
            else:
                data['customer'] = int(cust_str)
        if 'project' in data and 'customer' not in data:
            proj_id = data.get('project')
            inv = None
            if proj_id is not None and proj_id != '':
                p_str = str(proj_id).strip()
                inv = Investigation.objects.filter(investigation_id__iexact=p_str).first()
                if not inv and is_valid_pk_int(p_str):
                    inv = Investigation.objects.filter(pk=int(p_str)).first()
            if inv:
                data['customer'] = inv.customer_id
                if not is_valid_pk_int(p_str):
                    data['project'] = inv.pk
        elif 'project' in data and data.get('project') is not None and data.get('project') != '':
            p_str = str(data.get('project')).strip()
            if not is_valid_pk_int(p_str):
                inv = Investigation.objects.filter(investigation_id__iexact=p_str).first()
                if inv:
                    data['project'] = inv.pk
        return super().to_internal_value(data)

    def create(self, validated_data):
        validated_data.pop('project', None)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop('project', None)
        return super().update(instance, validated_data)


class CustomerSerializer(serializers.ModelSerializer):
    contacts = CustomerContactSerializer(many=True, read_only=True)
    investigations_count = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = [
            'id',
            'name',
            'customer_id',
            'notes',
            'contacts',
            'investigations_count',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'contacts', 'investigations_count', 'created_at', 'updated_at']

    def to_internal_value(self, data):
        return super().to_internal_value(_sanitize_payload_strings(data))

    def validate_name(self, value: str) -> str:
        cleaned = re.sub(r'[\x00-\x1f\x7f]+', ' ', str(value or '')).strip()
        if not cleaned:
            raise serializers.ValidationError("Customer name cannot be blank.")
        return cleaned

    def validate_customer_id(self, value: str) -> str:
        cleaned = re.sub(r'[\x00-\x1f\x7f]+', '', str(value or '')).strip()
        if not cleaned:
            raise serializers.ValidationError("Customer ID cannot be blank.")
        if any(sep in cleaned for sep in ('/', '\\')) or '..' in cleaned:
            raise serializers.ValidationError("Customer ID cannot contain path separators or '..'.")
        return cleaned

    def get_investigations_count(self, obj) -> int:
        annotated = getattr(obj, 'investigations_count_val', None)
        if annotated is not None:
            return int(annotated)
        return obj.investigations.count()


class ExternalResearchSerializer(serializers.ModelSerializer):
    investigation = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
    )
    project = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
        write_only=True,
    )

    class Meta:
        model = ExternalResearch
        fields = [
            'id',
            'investigation',
            'project',
            'link',
            'summary',
            'analyst_name',
            'created_at',
        ]
        read_only_fields = ['id', 'created_at']

    def to_internal_value(self, data):
        return super().to_internal_value(_resolve_investigation_reference(data))

    def validate_link(self, value):
        return validate_safe_link(value)

    def create(self, validated_data):
        if 'project' in validated_data and 'investigation' not in validated_data:
            validated_data['investigation'] = validated_data.pop('project')
        elif 'project' in validated_data:
            validated_data.pop('project')
        return super().create(validated_data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        inv_code = getattr(instance.investigation, 'investigation_id', '') if instance.investigation else ''
        ret['investigation_id'] = inv_code
        ret['investigation_code'] = inv_code
        ret['project'] = instance.investigation_id
        return ret


class LessonLearnedSerializer(serializers.ModelSerializer):
    investigation = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
    )
    project = serializers.PrimaryKeyRelatedField(
        queryset=Investigation.objects.all(),
        required=False,
        write_only=True,
    )

    class Meta:
        model = LessonLearned
        fields = [
            'id',
            'investigation',
            'project',
            'issue_identified',
            'detailed_description',
            'solution_remediation',
            'action_owner',
            'analyst_name',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def to_internal_value(self, data):
        return super().to_internal_value(_resolve_investigation_reference(data))

    def validate(self, attrs):
        if self.instance is None and 'investigation' not in attrs and 'project' not in attrs:
            raise serializers.ValidationError({'investigation': 'This field is required.'})
        fields_to_check = (
            'issue_identified',
            'detailed_description',
            'solution_remediation',
            'action_owner',
        )
        merged = {}
        for f in fields_to_check:
            if f in attrs:
                merged[f] = attrs.get(f) or ''
            elif self.instance is not None:
                merged[f] = getattr(self.instance, f, '') or ''
            else:
                merged[f] = ''
        if not any(str(val).strip() for val in merged.values()):
            raise serializers.ValidationError(
                'At least one Lessons Learned field must be provided.'
            )
        return attrs

    def create(self, validated_data):
        if 'project' in validated_data and 'investigation' not in validated_data:
            validated_data['investigation'] = validated_data.pop('project')
        elif 'project' in validated_data:
            validated_data.pop('project')
        return super().create(validated_data)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        inv_code = getattr(instance.investigation, 'investigation_id', '') if instance.investigation else ''
        ret['investigation_id'] = inv_code
        ret['investigation_code'] = inv_code
        ret['project'] = instance.investigation_id
        return ret


class InvestigationSerializer(serializers.ModelSerializer):
    investigation_id = serializers.CharField(required=False, allow_blank=True)
    customer_detail = CustomerSerializer(source='customer', read_only=True)
    customer_contacts = CustomerContactSerializer(source='customer.contacts', many=True, read_only=True)
    customer_name = serializers.CharField(source='customer.name', read_only=True)
    customer_code = serializers.CharField(source='customer.customer_id', read_only=True)
    customer_id = serializers.SerializerMethodField()
    customer = serializers.PrimaryKeyRelatedField(
        queryset=Customer.objects.all(),
        required=False,
        allow_null=True,
    )
    related_incidents = RelatedIncidentSerializer(many=True, read_only=True)
    external_research_items = ExternalResearchSerializer(many=True, read_only=True)
    lessons_learned = LessonLearnedSerializer(many=True, read_only=True)
    timeline_evidence = serializers.SerializerMethodField()
    evidence_count = serializers.SerializerMethodField()
    key_evidence_count = serializers.SerializerMethodField()
    analysts_contributing = serializers.SerializerMethodField()
    mitre_summary = serializers.SerializerMethodField()
    artifact_folder_path = serializers.CharField(
        source='artifact_folder_absolute_path',
        read_only=True,
    )
    archive_files = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    locked_by_username = serializers.SerializerMethodField()
    locked_by_display = serializers.SerializerMethodField()

    class Meta:
        model = Investigation
        fields = [
            'id',
            'investigation_id',
            'customer',
            'customer_detail',
            'customer_name',
            'customer_code',
            'customer_id',
            'title',
            'ticket_id',
            'ticket_link',
            'summary',
            'action_plan',
            'key_customer_contacts',
            'customer_contacts',
            'related_incidents',
            'key_assets_affected',
            'key_users_affected',
            'key_malicious_indicators',
            'external_research_link',
            'external_research_summary',
            'external_research_items',
            'lessons_learned',
            'status',
            'status_display',
            'is_customer_reported',
            'is_locked',
            'locked_by',
            'locked_by_username',
            'locked_by_display',
            'locked_at',
            'lead_analyst',
            'lead_analyst_user',
            'artifact_folder',
            'artifact_folder_path',
            'archive_files',
            'timeline_events',
            'evidence_count',
            'key_evidence_count',
            'analysts_contributing',
            'mitre_summary',
            'timeline_evidence',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'customer_detail',
            'customer_name',
            'customer_code',
            'customer_contacts',
            'is_locked',
            'locked_by',
            'locked_by_username',
            'locked_by_display',
            'locked_at',
            'artifact_folder',
            'artifact_folder_path',
            'archive_files',
            'timeline_events',
            'created_at',
            'updated_at',
        ]

    def to_internal_value(self, data):
        data = _sanitize_payload_strings(data)
        if data.get('customer') == '':
            data['customer'] = None
        if data.get('lead_analyst_user') == '':
            data['lead_analyst_user'] = None

        cust_val = data.get('customer') or data.get('customer_id') or data.get('customer_code')
        if cust_val is not None and cust_val != '':
            cust_str = str(cust_val).strip()
            if isinstance(cust_val, str) and not is_valid_pk_int(cust_str):
                if any(sep in cust_str for sep in ('/', '\\')) or '..' in cust_str:
                    raise serializers.ValidationError({
                        'customer': "Customer identifier cannot contain path separators or '..'."
                    })
                cust_obj = Customer.objects.filter(customer_id__iexact=cust_str).first()
                if not cust_obj:
                    cust_obj = Customer.objects.filter(name__iexact=cust_str).first()
                if cust_obj:
                    data['customer'] = cust_obj.pk
                else:
                    cust_name = (data.get('customer_name') or f"Customer {cust_str}").strip()
                    cust_obj, _ = Customer.objects.get_or_create(
                        customer_id=cust_str[:64],
                        defaults={'name': cust_name[:255]},
                    )
                    data['customer'] = cust_obj.pk
            elif is_valid_pk_int(cust_str):
                pk_val = int(cust_str)
                cust_obj = Customer.objects.filter(pk=pk_val).first()
                if not cust_obj:
                    cust_obj = Customer.objects.filter(customer_id=cust_str).first()
                if cust_obj:
                    data['customer'] = cust_obj.pk

        inv_code = data.get('investigation_id') or data.get('code')
        if inv_code is not None and isinstance(inv_code, str):
            data['investigation_id'] = inv_code.strip().upper()

        return super().to_internal_value(data)

    def validate_investigation_id(self, value: str) -> str:
        cleaned = str(value or '').strip().upper()
        if not cleaned:
            return ''
        if not re.match(r'^[A-Z0-9][A-Z0-9_-]{0,31}$', cleaned):
            raise serializers.ValidationError(
                "Investigation ID must be 1-32 alphanumeric characters (hyphens and underscores allowed)."
            )
        qs = Investigation.objects.filter(investigation_id__iexact=cleaned)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(f"Investigation with ID '{cleaned}' already exists.")
        return cleaned

    def validate_ticket_link(self, value):
        return validate_safe_link(value)

    def validate_external_research_link(self, value):
        return validate_safe_link(value)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        ret['investigation_id'] = instance.investigation_id
        ret['code'] = instance.investigation_id
        ret['customer_code'] = instance.customer.customer_id if instance.customer else ""
        ret['customer_id'] = instance.customer.customer_id if instance.customer else ""
        ret['customer_pk'] = instance.customer.id if instance.customer else None
        return ret

    def get_customer_id(self, obj) -> str:
        if obj.customer_id and obj.customer:
            return obj.customer.customer_id
        return ""

    def get_locked_by_username(self, obj) -> str:
        if obj.locked_by_id and obj.locked_by:
            return obj.locked_by.username
        return ""

    def get_locked_by_display(self, obj) -> str:
        if obj.locked_by_id and obj.locked_by:
            return get_user_display_name(obj.locked_by)
        return ""

    def _get_ordered_evidence_list(self, obj) -> list:
        cached = getattr(obj, '_cached_timeline_evidence', None)
        if cached is not None:
            return cached
        items = list(obj.get_timeline_evidence())
        obj._cached_timeline_evidence = items
        return items

    def get_timeline_evidence(self, obj):
        items = self._get_ordered_evidence_list(obj)
        return EvidenceItemSerializer(items, many=True, context=self.context).data

    def get_evidence_count(self, obj):
        return len(self._get_ordered_evidence_list(obj))

    def get_key_evidence_count(self, obj):
        return sum(1 for item in self._get_ordered_evidence_list(obj) if item.is_key_evidence)

    def get_analysts_contributing(self, obj):
        analysts = set()
        if obj.lead_analyst:
            analysts.add(obj.lead_analyst)
        for item in self._get_ordered_evidence_list(obj):
            name = item.analyst_name
            if name and name.strip():
                analysts.add(name.strip())
        return sorted(analysts)

    def get_mitre_summary(self, obj):
        return collect_mitre_summary(self._get_ordered_evidence_list(obj))

    def get_archive_files(self, obj):
        if not obj.artifact_folder:
            return []
        artifacts_root = Path(settings.ARTIFACTS_ROOT).resolve()
        safe_folder = os.path.basename(str(obj.artifact_folder).replace("\\", "/"))
        if not safe_folder or safe_folder in {".", ".."}:
            return []
        folder_path = (artifacts_root / safe_folder).resolve()
        if folder_path.parent != artifacts_root or not folder_path.exists():
            return []
        files = []
        for file_path in sorted(folder_path.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(artifacts_root)
                files.append({
                    "relative_path": str(rel),
                    "subfolder": str(file_path.parent.relative_to(folder_path)),
                    "name": file_path.name,
                    "size_bytes": file_path.stat().st_size,
                    "url": f"{settings.MEDIA_URL}{rel}",
                })
        return files

    def create(self, validated_data):
        customer = validated_data.get('customer')
        initial_data = getattr(self, 'initial_data', {})
        if not customer:
            cust_name = (initial_data.get('customer_name') or '').strip()
            cust_code = (initial_data.get('customer_id') or initial_data.get('customer_code') or '').strip()
            if not cust_name and not cust_code:
                customer, _ = Customer.objects.get_or_create(
                    name="Default Organization",
                    defaults={"customer_id": "DEFAULT-ORG"},
                )
            else:
                cust_name = cust_name or f"Customer {cust_code}"
                cust_code = cust_code or f"CUST-{cust_name[:20]}"
                customer, _ = Customer.objects.get_or_create(
                    name=cust_name,
                    defaults={"customer_id": cust_code},
                )
            validated_data['customer'] = customer

        lead_user = validated_data.get('lead_analyst_user')
        if lead_user and not validated_data.get('lead_analyst'):
            validated_data['lead_analyst'] = get_user_display_name(lead_user)

        return super().create(validated_data)

    def update(self, instance, validated_data):
        lead_user = validated_data.get('lead_analyst_user')
        if lead_user and not validated_data.get('lead_analyst'):
            validated_data['lead_analyst'] = get_user_display_name(lead_user)
        return super().update(instance, validated_data)


ProjectSerializer = InvestigationSerializer
