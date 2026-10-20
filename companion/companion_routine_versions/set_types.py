# -*- coding: utf-8 -*-

# wger-companion S-159 - 'cooldown' as one more set type. wger's SlotEntry.type is a CharField restricted to
# ExerciseType.choices (checked by the REST serializer), and that enum lives in upstream code the fork must not edit. The
# column is a plain varchar, so adding the value to the field's choices at startup is all the API needs; no migration.
COOLDOWN = ('cooldown', 'Cooldown')


def register_cooldown():
    from wger.manager.models import SlotEntry

    field = SlotEntry._meta.get_field('type')
    if COOLDOWN not in field.choices:
        field.choices = [*field.choices, COOLDOWN]
