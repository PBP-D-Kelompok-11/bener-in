from rest_framework import serializers

from authentication.models import KategoriBarang, MitraReparasi
from repair.models import RepairRequest, RepairStatusHistory

from .serializers import RepairSerializer


def allowed_transitions(repair, role):
    return [
        target
        for target, actor in RepairRequest.TRANSITIONS.get(repair.status, {}).items()
        if actor == role
    ]


class RepairHistorySerializer(serializers.ModelSerializer):
    actor_role = serializers.SerializerMethodField()

    class Meta:
        model = RepairStatusHistory
        fields = ('from_status', 'to_status', 'occurred_at', 'actor_role', 'reason')

    def get_actor_role(self, event):
        if event.customer_actor_id is not None:
            return 'customer'
        if event.mitra_actor_id is not None:
            return 'mitra'
        return None


class RepairDetailSerializer(RepairSerializer):
    allowed_actions = serializers.SerializerMethodField()
    allowed_transitions = serializers.SerializerMethodField()
    status_history = RepairHistorySerializer(many=True, read_only=True)

    class Meta(RepairSerializer.Meta):
        fields = RepairSerializer.Meta.fields + (
            'allowed_actions', 'allowed_transitions', 'status_history',
        )

    def get_allowed_actions(self, repair):
        transitions = self.get_allowed_transitions(repair)
        if RepairRequest.Status.CANCELLED in transitions:
            return ['edit', 'cancel']
        return ['transition'] if transitions else []

    def get_allowed_transitions(self, repair):
        return allowed_transitions(repair, self.context['request'].user.role)


class RepairInputSerializer(serializers.Serializer):
    def validate(self, attrs):
        errors = {
            field: ['This field is not allowed.']
            for field in self.initial_data
            if field not in self.fields
        }
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class RepairListQuerySerializer(serializers.Serializer):
    scope = serializers.ChoiceField(choices=('all', 'pending', 'active', 'history'), default='all')
    before = serializers.IntegerField(required=False, min_value=1, max_value=2**63 - 1)


class RepairEditSerializer(RepairInputSerializer):
    item_name = serializers.CharField(
        max_length=RepairRequest._meta.get_field('item_name').max_length,
    )
    description = serializers.CharField()


class RepairCreateSerializer(RepairEditSerializer):
    category = serializers.ChoiceField(choices=KategoriBarang.choices)
    mitra_id = serializers.PrimaryKeyRelatedField(
        source='mitra',
        queryset=MitraReparasi.objects.filter(is_active=True),
        pk_field=serializers.IntegerField(min_value=1, max_value=2**63 - 1),
    )


class RepairTransitionSerializer(RepairInputSerializer):
    expected_status = serializers.ChoiceField(choices=RepairRequest.Status.choices)
    target_status = serializers.ChoiceField(choices=RepairRequest.Status.choices)
    reason = serializers.CharField(required=False, default='', allow_blank=True, max_length=2000)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs['target_status'] in RepairRequest.REASON_REQUIRED and not attrs['reason']:
            raise serializers.ValidationError({'reason': 'A reason is required for this outcome.'})
        return attrs
