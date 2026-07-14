use std::env;
use std::ffi::{c_int, c_ulong};
use std::fs;
use std::io;
use std::os::fd::AsRawFd;
use std::path::{Path, PathBuf};

const FICLONE: c_ulong = 0x4004_9409;

unsafe extern "C" {
    fn ioctl(fd: c_int, request: c_ulong, ...) -> c_int;
}

fn clone_or_copy_file(src: &Path, dst: &Path) -> io::Result<()> {
    if let Some(parent) = dst.parent() {
        fs::create_dir_all(parent)?;
    }

    let src_file = fs::File::open(src)?;
    let dst_file = fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(dst)?;

    let cloned = unsafe { ioctl(dst_file.as_raw_fd(), FICLONE, src_file.as_raw_fd()) } == 0;
    if !cloned {
        fs::copy(src, dst)?;
    }

    let metadata = fs::symlink_metadata(src)?;
    fs::set_permissions(dst, metadata.permissions())?;
    Ok(())
}

fn copy_tree(src: &Path, dst: &Path) -> io::Result<()> {
    let metadata = fs::symlink_metadata(src)?;
    if metadata.is_dir() {
        fs::create_dir_all(dst)?;
        fs::set_permissions(dst, metadata.permissions())?;
        for entry in fs::read_dir(src)? {
            let entry = entry?;
            copy_tree(&entry.path(), &dst.join(entry.file_name()))?;
        }
        return Ok(());
    }

    if metadata.file_type().is_symlink() {
        let target = fs::read_link(src)?;
        if let Some(parent) = dst.parent() {
            fs::create_dir_all(parent)?;
        }
        std::os::unix::fs::symlink(target, dst)?;
        return Ok(());
    }

    if metadata.is_file() {
        clone_or_copy_file(src, dst)?;
    }
    Ok(())
}

fn usage(program: &str) -> String {
    format!("usage: {program} <source-dir> <dest-dir>")
}

fn main() -> io::Result<()> {
    let args: Vec<String> = env::args().collect();
    if args.len() != 3 {
        eprintln!("{}", usage(args.first().map(String::as_str).unwrap_or("host-copy-helper")));
        std::process::exit(2);
    }

    let src = PathBuf::from(&args[1]);
    let dst = PathBuf::from(&args[2]);
    if !src.is_dir() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("source is not a directory: {}", src.display()),
        ));
    }
    if dst.exists() {
        return Err(io::Error::new(
            io::ErrorKind::AlreadyExists,
            format!("destination already exists: {}", dst.display()),
        ));
    }

    copy_tree(&src, &dst)?;
    println!("copied {} -> {}", src.display(), dst.display());
    Ok(())
}
