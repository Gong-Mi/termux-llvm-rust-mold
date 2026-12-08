#include <iostream>
#include <stdexcept>
#include <string>
int main(int argc, char **argv) {
    std::string s = argc > 1 ? argv[1] : "NDK_DYNAMIC_CPP_OK";
    try { throw std::runtime_error(s); }
    catch (const std::runtime_error &e) { std::cout << e.what() << '\n'; }
}
