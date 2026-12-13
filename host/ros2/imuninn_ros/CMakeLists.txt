cmake_minimum_required(VERSION 3.16)
project(imuninn_ros)

if(NOT CMAKE_CXX_STANDARD)
  set(CMAKE_CXX_STANDARD 17)
  set(CMAKE_CXX_STANDARD_REQUIRED ON)
endif()
# colcon passes no build type, and without one the node (video decoding, depth unpacking) is
# compiled without optimisation.
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()
if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(ament_cmake_python REQUIRED)
find_package(rclcpp REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(diagnostic_msgs REQUIRED)
find_package(std_srvs REQUIRED)
find_package(rcl_interfaces REQUIRED)
find_package(tf2 REQUIRED)
find_package(tf2_ros REQUIRED)
find_package(Threads REQUIRED)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LZ4 REQUIRED IMPORTED_TARGET liblz4)
pkg_check_modules(FFMPEG REQUIRED IMPORTED_TARGET libavcodec libavutil libswscale)
pkg_check_modules(ZSTD IMPORTED_TARGET libzstd)

# protobuf: newer releases ship a CMake config (and need abseil, which the config brings in);
# distro packages (Ubuntu 22.04 / 24.04) are found by CMake's FindProtobuf module.
find_package(Protobuf CONFIG QUIET)
if(NOT Protobuf_FOUND)
  find_package(Protobuf REQUIRED)
endif()
if(TARGET protobuf::protoc)
  set(IMUNINN_PROTOC $<TARGET_FILE:protobuf::protoc>)
else()
  set(IMUNINN_PROTOC ${Protobuf_PROTOC_EXECUTABLE})
endif()

# ---------------------------------------------------------------------------------------------
# The package lives in the iMuninn repository (host/ros2/imuninn_ros) and builds against the
# sources next to it: the wire protocol, the C++ client and the frame constants. Resolve
# symlinks first so a workspace that links only this directory still finds them.
# ---------------------------------------------------------------------------------------------
get_filename_component(_pkg_dir "${CMAKE_CURRENT_SOURCE_DIR}" REALPATH)
get_filename_component(_default_root "${_pkg_dir}/../../.." ABSOLUTE)
set(IMUNINN_ROOT "${_default_root}" CACHE PATH "Root of the iMuninn repository")
set(IMUNINN_PROTO "${IMUNINN_ROOT}/protocol/imuninn.proto")
set(IMUNINN_CPP "${IMUNINN_ROOT}/host/cpp")
set(IMUNINN_FRAMES "${IMUNINN_ROOT}/protocol/frames")
foreach(_f "${IMUNINN_PROTO}" "${IMUNINN_CPP}/src/client.cpp" "${IMUNINN_FRAMES}/convention.json"
           "${IMUNINN_FRAMES}/iphone-frames.json")
  if(NOT EXISTS "${_f}")
    message(FATAL_ERROR "${_f} not found. Build imuninn_ros inside a checkout of the iMuninn repository, "
                        "or pass -DIMUNINN_ROOT=<path to the repository>.")
  endif()
endforeach()

set(GEN_DIR "${CMAKE_CURRENT_BINARY_DIR}/gen")
file(MAKE_DIRECTORY "${GEN_DIR}")

# proto3 `optional` needs a flag before protoc 3.15 (Ubuntu 22.04 ships 3.12).
set(_protoc_flags "")
if(DEFINED Protobuf_VERSION AND Protobuf_VERSION VERSION_LESS 3.15)
  set(_protoc_flags --experimental_allow_proto3_optional)
endif()
add_custom_command(
  OUTPUT "${GEN_DIR}/imuninn.pb.cc" "${GEN_DIR}/imuninn.pb.h"
  COMMAND ${IMUNINN_PROTOC} ${_protoc_flags} -I "${IMUNINN_ROOT}/protocol" --cpp_out=${GEN_DIR} "${IMUNINN_PROTO}"
  DEPENDS "${IMUNINN_PROTO}"
  COMMENT "protoc imuninn.proto"
  VERBATIM)

add_custom_command(
  OUTPUT "${GEN_DIR}/frames_data.hpp"
  COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/cmake/gen_frames_header.py"
          "${IMUNINN_FRAMES}/convention.json" "${IMUNINN_FRAMES}/iphone-frames.json" "${GEN_DIR}/frames_data.hpp"
  DEPENDS cmake/gen_frames_header.py "${IMUNINN_FRAMES}/convention.json" "${IMUNINN_FRAMES}/iphone-frames.json"
  COMMENT "frame constants -> frames_data.hpp"
  VERBATIM)

# The C++ client (host/cpp) and the generated protocol code.
add_library(imuninn_client STATIC "${IMUNINN_CPP}/src/client.cpp" "${GEN_DIR}/imuninn.pb.cc")
set_target_properties(imuninn_client PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_include_directories(imuninn_client PUBLIC "${IMUNINN_CPP}/include" "${GEN_DIR}")
target_link_libraries(imuninn_client PUBLIC protobuf::libprotobuf Threads::Threads)
target_compile_options(imuninn_client PRIVATE -w)   # generated code

# Conversions and decoders, shared by the node and the tests.
add_library(imuninn_ros_core STATIC src/frames.cpp src/codecs.cpp "${GEN_DIR}/frames_data.hpp")
set_target_properties(imuninn_ros_core PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_include_directories(imuninn_ros_core PUBLIC include "${GEN_DIR}")
target_link_libraries(imuninn_ros_core PUBLIC imuninn_client PkgConfig::LZ4 PkgConfig::FFMPEG)
if(ZSTD_FOUND)
  target_link_libraries(imuninn_ros_core PUBLIC PkgConfig::ZSTD)
  target_compile_definitions(imuninn_ros_core PRIVATE IMUNINN_ROS_HAVE_ZSTD)
endif()
ament_target_dependencies(imuninn_ros_core PUBLIC tf2)

add_executable(imuninn_node src/imuninn_node.cpp)
target_link_libraries(imuninn_node imuninn_ros_core)
ament_target_dependencies(imuninn_node rclcpp sensor_msgs geometry_msgs diagnostic_msgs std_srvs rcl_interfaces tf2 tf2_ros)

install(TARGETS imuninn_node DESTINATION lib/${PROJECT_NAME})

# Python node (same interface), launch files and example configuration.
ament_python_install_package(${PROJECT_NAME})
install(PROGRAMS scripts/imuninn_node_py DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY launch config DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_gtest(test_core test/test_core.cpp)
  target_link_libraries(test_core imuninn_ros_core)
  # Reference values written by test/gen_reference.py from the Python package (committed).
  target_compile_definitions(test_core PRIVATE
    REFERENCE_FILE="${CMAKE_CURRENT_SOURCE_DIR}/test/reference.txt"
    H264_FILE="${CMAKE_CURRENT_SOURCE_DIR}/test/data/testsrc_64x48.h264")
  # Both nodes against a fake phone on localhost. The nodes are taken from the build tree, so
  # the test does not depend on an installed copy. Skipped when the iMuninn Python client
  # (pip install "imuninn[video]") is not available.
  # The client usually lives in a virtual environment, so the two Python tests run with the
  # python3 that is on PATH when `colcon test` is called, as the Python node does, and not with
  # the interpreter CMake found (and cached) when the package was configured.
  ament_add_pytest_test(test_bridge test/test_bridge.py
    PYTHON_EXECUTABLE python3
    TIMEOUT 300
    ENV IMUNINN_NODE_CPP=$<TARGET_FILE:imuninn_node>)
  ament_add_pytest_test(test_launch test/test_launch.py
    PYTHON_EXECUTABLE python3)
endif()

ament_package()
