from rest_framework import serializers

from authentication.models import Customer, KategoriBarang, MitraReparasi
from repair.models import RepairRequest
from reviews.models import Review


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(trim_whitespace=False, write_only=True)


class AccountSerializer(serializers.Serializer):
    id = serializers.IntegerField(source='pk')
    username = serializers.CharField()
    nama_lengkap = serializers.CharField()
    role = serializers.CharField()


class RepairSerializer(serializers.ModelSerializer):
    mitra_id = serializers.IntegerField(read_only=True)
    mitra_name = serializers.CharField(source='mitra.nama_usaha', read_only=True)

    class Meta:
        model = RepairRequest
        fields = (
            'id', 'category', 'item_name', 'description', 'status',
            'mitra_id', 'mitra_name', 'created_at', 'updated_at',
        )


class MitraSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source='nama_usaha')
    address = serializers.CharField(source='alamat')
    lat = serializers.FloatField(source='latitude')
    lng = serializers.FloatField(source='longitude')
    phone = serializers.SerializerMethodField()

    class Meta:
        model = MitraReparasi
        fields = ('id', 'name', 'address', 'layanan', 'lat', 'lng', 'phone')

    def get_phone(self, mitra):
        return mitra.no_hp if self.context['request'].user.is_authenticated else ''


class MitraUpdateSerializer(serializers.ModelSerializer):
    name = serializers.CharField(source='nama_usaha', max_length=150)
    address = serializers.CharField(source='alamat')
    phone = serializers.CharField(source='no_hp', max_length=30)
    layanan = serializers.JSONField()

    class Meta:
        model = MitraReparasi
        fields = ('name', 'address', 'layanan', 'phone')

    def validate_layanan(self, value):
        if not isinstance(value, list) or not value:
            raise serializers.ValidationError(
                'Layanan harus berupa daftar kategori yang tidak kosong.'
            )

        valid_choices = set(KategoriBarang.values)
        cleaned = []
        for item in value:
            if not isinstance(item, str) or item not in valid_choices:
                raise serializers.ValidationError(
                    f'Kategori layanan tidak valid: {item}'
                )
            if item not in cleaned:
                cleaned.append(item)

        return cleaned


class NearbyMitraQuerySerializer(serializers.Serializer):
    lat = serializers.FloatField(min_value=-90, max_value=90)
    lng = serializers.FloatField(min_value=-180, max_value=180)
    radius_km = serializers.FloatField(max_value=100, default=10)
    category = serializers.ChoiceField(choices=KategoriBarang.choices, required=False)


class BadgeSerializer(serializers.Serializer):
    name = serializers.CharField()
    min = serializers.IntegerField()
    unlocked = serializers.BooleanField()


class ImpactSummarySerializer(serializers.Serializer):
    saved_count = serializers.IntegerField()
    badges = BadgeSerializer(many=True)
    current_badge = BadgeSerializer(allow_null=True)
    next_badge = BadgeSerializer(allow_null=True)
    progress_percent = serializers.IntegerField()
    remaining = serializers.IntegerField()


class ReviewSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(
        source='repair_request.item_name',
        read_only=True,
    )

    mitra_id = serializers.IntegerField(
        source='repair_request.mitra_id',
        read_only=True,
    )

    mitra_name = serializers.CharField(
        source='repair_request.mitra.nama_usaha',
        read_only=True,
    )

    rating = serializers.IntegerField(
        min_value=1,
        max_value=5,
    )

    class Meta:
        model = Review
        fields = (
            'id',
            'repair_request',
            'item_name',
            'mitra_id',
            'mitra_name',
            'rating',
            'comment',
            'created_at',
            'updated_at',
        )

        read_only_fields = (
            'id',
            'created_at',
            'updated_at',
        )

    def validate_repair_request(self, repair):
        user = self.context['request'].user

        if not isinstance(user, Customer) or repair.customer_id != user.pk:
            raise serializers.ValidationError(
                'Kamu hanya bisa mengulas reparasi milikmu sendiri.'
            )

        if not repair.is_successful:
            raise serializers.ValidationError(
                'Review hanya bisa diberikan setelah reparasi selesai.'
            )

        if self.instance is not None:
            if repair.pk != self.instance.repair_request_id:
                raise serializers.ValidationError(
                    'Permintaan reparasi tidak dapat diubah.'
                )

        elif Review.objects.filter(repair_request=repair).exists():
            raise serializers.ValidationError(
                'Reparasi ini sudah memiliki review.'
            )

        return repair