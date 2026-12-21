    def test_kde_cli_tools_maps_to_fedora_package(self):
        result = convert_debian_dependencies({"Depends": "kde-cli-tools"})
        self.assertEqual(result, ["Requires: kde-cli-tools"])

    def test_unmapped_non_library_dependency_fails_closed(self):
