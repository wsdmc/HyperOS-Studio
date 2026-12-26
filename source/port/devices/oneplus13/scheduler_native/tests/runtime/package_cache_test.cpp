#include "package_cache.h"
#include <cassert>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>

int main(int argc,char**argv) {
    assert(argc==2);
    namespace fs=std::filesystem;
    fs::path base=argv[1],root=base/"package_cache",outside=base/"outside";
    fs::create_directories(root/"version");fs::create_directories(outside);
    auto write=[](const fs::path& p){std::ofstream f(p);f<<"fixture";};
    write(root/"version/MIUISecurityCenter-16-465321186");
    write(root/"version/UnrelatedPackage-16-1");
    write(outside/"MIUISecurityCenter-external");
    fs::create_symlink(outside/"MIUISecurityCenter-external",root/"version/MIUISecurityCenter-symlink");
    fs::create_directory_symlink(outside,root/"linked-version");
    fs::create_directories(root/"version/MIUISecurityCenter-directory");
    write(root/"version/MIUISecurityCenter-directory/child");
    auto r=invalidateSecurityCenterCache(root.c_str());
    assert(r.removed==1 && r.failed==0);
    assert(!fs::exists(root/"version/MIUISecurityCenter-16-465321186"));
    assert(fs::exists(root/"version/UnrelatedPackage-16-1"));
    assert(fs::exists(outside/"MIUISecurityCenter-external"));
    assert(fs::is_symlink(root/"version/MIUISecurityCenter-symlink"));
    assert(fs::exists(root/"version/MIUISecurityCenter-directory/child"));
    r=invalidateSecurityCenterCache(root.c_str());assert(r.removed==0&&r.failed==0);
    std::cout<<"PASS exact SecurityCenter regular cache only, symlinks/directories/unrelated files preserved, repeat harmless\n";
}
