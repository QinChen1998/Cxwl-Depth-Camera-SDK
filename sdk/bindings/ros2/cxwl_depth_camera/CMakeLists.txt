cmake_minimum_required(VERSION 3.16)
project(cxwl_depth_camera LANGUAGES CXX)

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rcl_interfaces REQUIRED)
find_package(std_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(CxwlDepthSdk 3.3 CONFIG REQUIRED)

add_executable(camera_node src/camera.cpp)
target_compile_features(camera_node PRIVATE cxx_std_17)
target_link_libraries(camera_node CXWL::DepthSdk)
ament_target_dependencies(camera_node rclcpp rcl_interfaces std_msgs sensor_msgs)
if(NOT EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/src/SampleJson.h")
  # Build from the source tree with its matching header-only helpers.
  target_include_directories(camera_node BEFORE PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/../../.." "${CMAKE_CURRENT_SOURCE_DIR}/../../../examples")
endif()
if(MSVC)
  target_compile_definitions(camera_node PRIVATE NOMINMAX WIN32_LEAN_AND_MEAN)
  target_compile_options(camera_node PRIVATE /bigobj /utf-8)
elseif(UNIX)
  set_property(TARGET camera_node PROPERTY INSTALL_RPATH_USE_LINK_PATH TRUE)
endif()

install(TARGETS camera_node DESTINATION lib/${PROJECT_NAME})
install(DIRECTORY launch config rviz DESTINATION share/${PROJECT_NAME})
ament_package()
