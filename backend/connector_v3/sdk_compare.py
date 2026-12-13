"""Read-only package comparison using the executor's authorization descriptor."""
from ..adapters.package import canonical
from ..adapters.schema import APP_VERSION, version
from .package import permission_descriptor, permission_digest


def compare_packages(previous, candidate, *, host_version=APP_VERSION):
    old,old_files=previous.contents();new,new_files=candidate.contents()
    before=permission_descriptor(old);after=permission_descriptor(new)
    def public(package,manifest):
        return dict(version=manifest.version,publisher=package.publisher,digest=package.digest,
            permissions=permission_digest(manifest))
    old_version,new_version=version(old.version),version(new.version)
    old_caps,new_caps=set(old.required_host_capabilities),set(new.required_host_capabilities)
    return dict(id=new.id,same_platform=old.id==new.id,previous=public(previous,old),candidate=public(candidate,new),
        version_change='upgrade' if new_version>old_version else 'downgrade' if new_version<old_version else 'same',
        same_version_conflict=old.id==new.id and old_version==new_version and previous.digest!=candidate.digest,
        publisher_changed=previous.publisher!=candidate.publisher,
        permissions_changed=permission_digest(old)!=permission_digest(new),
        changed_sections=sorted(name for name in before.keys()|after.keys() if canonical(before.get(name))!=canonical(after.get(name))),
        binary_changed=old_files[old.entry]!=new_files[new.entry],
        capability_changes=dict(added=len(new_caps-old_caps),removed=len(old_caps-new_caps)),
        candidate_min_app=new.min_app,host_version=host_version,version_compatible=version(host_version)>=version(new.min_app),
        development_only=True)
