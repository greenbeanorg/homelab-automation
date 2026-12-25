# Prepare NetBox for the loaders: a "vmid" field on virtual machines, and the "sync"
# user, whose API token is printed once.
# It can view, add and change objects but not delete them: stale objects are
# listed for a person to remove. Runs inside NetBox, from merrick:
#   ssh ellsworth sudo docker exec -i netbox-app-netbox-1 \
#     /opt/netbox/netbox/manage.py shell --interface python < netbox/create-sync-user.py |
#     grep -o 'nbt_.*' | (umask 077; cat > ~/.netbox-token)
# Running it again replaces the token.
from core.models import ObjectType
from extras.models import CustomField
from users.models import ObjectPermission, Token, User

field, _ = CustomField.objects.get_or_create(name="vmid", defaults={"label": "VMID", "type": "integer"})
field.object_types.set(ObjectType.objects.filter(app_label="virtualization", model="virtualmachine"))

user, _ = User.objects.get_or_create(username="sync")
user.set_unusable_password()
user.save()
perm, _ = ObjectPermission.objects.get_or_create(name="sync: no delete", defaults={"actions": ["view", "add", "change"]})
perm.actions = ["view", "add", "change"]
perm.save()
perm.object_types.set(ObjectType.objects.filter(app_label__in=["dcim", "ipam", "virtualization"]))
perm.users.set([user])
Token.objects.filter(user=user).delete()
token = Token(user=user, version=2, write_enabled=True, description="merrick loaders")
token.save()
print(f"nbt_{token.key}.{token.token}")
