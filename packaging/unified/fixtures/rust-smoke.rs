fn main() {
    let v = std::thread::spawn(|| [13, 11, 18].iter().sum::<u32>()).join().unwrap();
    assert_eq!(v, 42);
    println!("RUST_LINK_AND_RUN_OK={v}");
}
