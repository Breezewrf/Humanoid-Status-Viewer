from setuptools import find_packages, setup

package_name = "humanoid_dashboard_bridge"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/launch", ["launch/humanoid_dashboard.launch.py"]),
    ],
    install_requires=["setuptools"],
    tests_require=["pytest"],
    zip_safe=True,
    maintainer="Humanoid Robotics",
    maintainer_email="robotics@example.com",
    description="Robot-side navigation safety and restricted web gateways",
    license="Apache-2.0",
    entry_points={
        "console_scripts": [
            "gateway = humanoid_dashboard_bridge.gateway:main",
            "web_gateway = humanoid_dashboard_bridge.web_gateway:main",
            "fake_nav2_server = humanoid_dashboard_bridge.fake_nav2_server:main",
        ]
    },
)
