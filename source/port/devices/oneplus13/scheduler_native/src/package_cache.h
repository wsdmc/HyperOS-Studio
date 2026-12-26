#pragma once
#include <cerrno>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

struct CacheInvalidation { int removed=0; int failed=0; };

// Only the package parse cache is invalidated. User data is never visited.
// Directory-FD traversal deliberately avoids following version/file symlinks.
inline CacheInvalidation invalidateSecurityCenterCache(const char* root) {
    CacheInvalidation result;
    int rootFd=open(root,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
    if(rootFd<0){if(errno!=ENOENT)++result.failed;return result;}
    DIR* roots=fdopendir(rootFd);
    if(!roots){close(rootFd);++result.failed;return result;}
    while(dirent* version=readdir(roots)) {
        if(version->d_name[0]=='.')continue;
        int versionFd=openat(rootFd,version->d_name,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
        if(versionFd<0)continue;
        DIR* entries=fdopendir(versionFd);
        if(!entries){close(versionFd);++result.failed;continue;}
        while(dirent* entry=readdir(entries)) {
            if(strncmp(entry->d_name,"MIUISecurityCenter-",19)!=0)continue;
            struct stat st{};
            if(fstatat(versionFd,entry->d_name,&st,AT_SYMLINK_NOFOLLOW)!=0){++result.failed;continue;}
            if(!S_ISREG(st.st_mode))continue;
            if(unlinkat(versionFd,entry->d_name,0)==0)++result.removed;
            else if(errno!=ENOENT)++result.failed;
        }
        closedir(entries);
    }
    closedir(roots);
    return result;
}
