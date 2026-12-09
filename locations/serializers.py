from rest_framework import serializers
from .models import RepairPlace, SavedPlace

class RepairPlaceSerializer(serializers.ModelSerializer):
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()

    class Meta:
        model = RepairPlace
        fields = ['id', 'name', 'category', 'latitude', 'longitude', 'address', 'phone']

class SavedPlaceSerializer(serializers.ModelSerializer):
    place = RepairPlaceSerializer(read_only=True)

    class Meta:
        model = SavedPlace
        fields = ['id', 'place', 'note', 'status', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_note(self, value):
        return ' '.join(value.split())