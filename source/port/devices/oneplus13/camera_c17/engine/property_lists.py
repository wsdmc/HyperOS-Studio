"""The two camera package lists shared by generation and ROM installation."""

CAMERA_PACKAGE_LISTS = ('persist.vendor.camera.privapp.list', 'vendor.camera.aux.packagelist')


def package_list_union(*values: str) -> str:
    packages = []
    for value in values:
        for raw in value.split(','):
            package = raw.strip()
            if package and package not in packages:
                packages.append(package)
    return ','.join(packages)
