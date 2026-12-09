package com.example.shop.di;

import com.example.shop.legacy.LegacyRepository;
import com.example.shop.legacy.LegacyRepositoryImpl;
import dagger.Module;
import dagger.Provides;

@Module
public class LegacyModule {
    @Provides
    LegacyRepository provideLegacyRepository() {
        return new LegacyRepositoryImpl();
    }
}
