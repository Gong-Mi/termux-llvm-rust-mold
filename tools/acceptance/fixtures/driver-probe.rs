#![feature(rustc_private)]
extern crate rustc_driver;

fn main() {
    assert!(rustc_driver::EXIT_SUCCESS == 0);
    let _ = rustc_driver::catch_with_exit_code(|| ());
    println!("RUSTC_DRIVER_LINK_RUN_OK");
}
